# Deploying ShareBox

This puts ShareBox on one Linux server with Docker: the UI, App API, gateway and Postgres, behind
[Caddy](https://caddyserver.com), which obtains and renews HTTPS certificates by itself. Only Caddy
is reachable from the internet.

## You need

- A Linux server with Docker and the Compose plugin. 2 GB of memory is a sensible minimum, because
  the UI is built on the server.
- Two names pointing at it (DNS A/AAAA records): one for the app, e.g. `sharebox.example.com`, and
  one for the gateway that guests' tools call, e.g. `gateway.sharebox.example.com`.
- Ports 80 and 443 open. Nothing else needs to be, apart from your SSH access.

## First deploy

```bash
git clone <your repository> sharebox && cd sharebox
cp .env.production.example .env.production
chmod 600 .env.production
```

Fill in `.env.production`: the two names, and two generated secrets.

```bash
openssl rand -hex 24      # POSTGRES_PASSWORD
openssl rand -base64 32   # VAULT_MASTER_KEY
```

**Save a copy of `VAULT_MASTER_KEY` somewhere safe, away from the server and the database backups.**
It encrypts owners' API keys. Without it, saved keys can't be read and every owner has to add theirs
again. Anyone who has both it and the database can read the keys.

```bash
alias sb='docker compose --env-file .env.production -f docker-compose.prod.yml'
sb up -d --build
sb ps
```

`migrate` should show as exited with code 0, and `api` and `gateway` as healthy. Then open
`https://<your app name>`.

The API and gateway refuse to start with unsafe settings and say which one is wrong; see
`sb logs api gateway`.

## Check it works

1. `curl https://<gateway name>/health` returns `{"status":"ok"}`.
2. Sign up, add a real provider key, create a small invite (say $1), and claim it from a second account.
3. Send a message in the web chat, then connect Claude Code, Codex or Cursor using **How to connect
   your tool**.
4. Compare the cost ShareBox shows with the provider's own usage page.
5. Revoke the grant. The next request must fail.

## Updating

```bash
sb exec -T db pg_dump -U sharebox -Fc sharebox > before-update.dump
git pull
sb up -d --build
```

Database migrations run before the new version starts. The gateway gets up to 60 seconds to finish
replies already in progress; new requests can fail for a few seconds during the switch.

## Backups

```bash
sb exec -T db pg_dump -U sharebox -Fc sharebox > sharebox-$(date +%F).dump
```

Run this daily (cron) and copy the file off the server. To restore into a fresh deployment:

```bash
sb up -d --wait db
sb exec -T db pg_restore -U sharebox -d sharebox --clean --if-exists < sharebox-2026-12-29.dump
sb up -d
```

## Prices

ShareBox turns tokens into dollars with its own price list, and refuses models that aren't on it.
**When a provider changes prices or releases a model, the list needs updating**, or guests are charged
the wrong amount against their budget. Edit `backend/src/sharebox/data/model_prices.json`, then:

```bash
sb build api
sb run --rm api python -m sharebox.pricing load
```

As a second line of defence, set a monthly spending limit on the provider's own site for any key you share.

## Limits

| Action | Limit |
|---|---|
| Wrong password, same address and account | 10 per 15 minutes |
| Sign-ins from one address | 50 per 15 minutes |
| Sign-ins to one account, from anywhere | 100 per 15 minutes |
| New accounts from one address | 20 per hour |
| Adding provider keys | 20 per hour per user |
| Access requests, new guest keys | 20 per hour per user |
| Model requests | set per grant by the owner |

They're defined in `backend/src/sharebox/core/ratelimit.py`.

## Security notes

- **Leave request logging off.** Invite links contain a token, so web server and API access logs would
  record it. The compose file already turns them off.
- **Another proxy in front of Caddy** (such as Cloudflare) makes every visitor look like one address,
  and they would share the per-address limits. Set Caddy's `trusted_proxies` if you add one.
- **If `VAULT_MASTER_KEY` leaks**, owners should delete their keys at the provider. There is no
  built-in way to change this key: set a new one and have owners add their keys again.
- **If a provider key leaks**, delete it in ShareBox (guests lose access at once) and at the provider.
