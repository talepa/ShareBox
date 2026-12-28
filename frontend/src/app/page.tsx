import Link from "next/link";
import Brand from "@/components/Brand";
import Mechanism from "@/components/Mechanism";
import SpendChart from "@/components/SpendChart";
import Voucher from "@/components/Voucher";

const OWNER = [
  ["Budget", "A hard cap in dollars. Each request is priced before it runs, so even twenty at once can't go over."],
  ["Time", "A duration or an end time. Access ends on its own, even with money left."],
  ["Providers & models", "Which of your keys pays for which provider, and optionally which models are allowed."],
  ["Rate limit", "Requests per minute, so one runaway loop can't drain the budget in seconds."],
  ["Controls", "Pause, extend, top up or revoke from your dashboard at any time."],
];

const GUEST = [
  ["Their own key", "A ShareBox key, shown once. It is useless anywhere except ShareBox."],
  ["One base URL", "Pasted into Claude Code, Codex CLI, Cursor, Cline, Continue, Aider — or the built-in web chat."],
  ["A live balance", "Spent, remaining and time left, always visible."],
  ["Privacy", "The owner sees cost, tokens and model per request. Never prompts or answers; ShareBox doesn't store them."],
];

export default function Home() {
  return (
    <>
      <header className="bar">
        <div className="wrap">
          <Brand />
          <nav aria-label="Main">
            <a href="#how" className="navlink hide-sm">How it works</a>
            <a href="#rules" className="navlink hide-sm">Rules</a>
            <Link href="/login" className="navlink">Sign in</Link>
            <Link href="/signup" className="btn solid sm">Create account</Link>
          </nav>
        </div>
      </header>

      <main>
        <section className="band hero">
          <div className="wrap hero-grid">
            <div>
              <h1>Lend someone AI credit. Keep your API key.</h1>
              <p className="lead">
                ShareBox turns your OpenAI, Anthropic or Google key into a voucher: a fixed amount, for a fixed
                time, for one person. They use it in their own coding tools. When the money or the time runs
                out, it stops. You can cancel it whenever you like.
              </p>
              <div className="cta">
                <Link href="/signup" className="btn solid">Create a free account</Link>
                <a href="#how" className="btn">How it works</a>
              </div>
            </div>
            <Voucher />
          </div>
        </section>

        <section className="band plane" id="how">
          <div className="wrap">
            <h2>What happens on every request</h2>
            <p className="mute">The guest never talks to the provider directly. Every call passes through ShareBox first.</p>
            <Mechanism />
          </div>
        </section>

        <section className="band">
          <div className="wrap">
            <div className="spec">
              <div>
                <h2>The owner sets</h2>
                <dl className="sheet">
                  {OWNER.map(([k, v]) => (<div key={k}><dt>{k}</dt><dd>{v}</dd></div>))}
                </dl>
              </div>
              <div>
                <h2>The guest gets</h2>
                <dl className="sheet">
                  {GUEST.map(([k, v]) => (<div key={k}><dt>{k}</dt><dd>{v}</dd></div>))}
                </dl>
              </div>
            </div>
          </div>
        </section>

        <section className="band plane">
          <div className="wrap">
            <h2>Example: $5 for three hours</h2>
            <p className="mute">
              Aman lends Riya $5 at 2:00 pm. She sets two values in Claude Code and keeps working.
            </p>
            <SpendChart />
          </div>
        </section>

        <section className="band ink" id="rules">
          <div className="wrap rules">
            <h2>Official API keys only</h2>
            <div>
              <p>
                ShareBox shares the API keys you create in a provider&apos;s developer console. It refuses
                Claude Pro/Max, ChatGPT Plus, Cursor and other subscription logins or tokens — sharing those
                breaks the provider&apos;s terms.
              </p>
              <ul>
                <li>Your key is encrypted at rest and never shown again, not even to you.</li>
                <li>Guest keys are stored as one-way hashes and shown exactly once.</li>
                <li>No prompts or answers are stored.</li>
                <li>Every key and grant change goes into an audit log.</li>
              </ul>
            </div>
          </div>
        </section>

        <section className="band">
          <div className="wrap closing">
            <h2>Write your first voucher</h2>
            <p className="mute">Add a key, set an amount and a time, send the link. About two minutes.</p>
            <div className="cta">
              <Link href="/signup" className="btn solid">Create a free account</Link>
              <Link href="/login" className="btn">Sign in</Link>
            </div>
          </div>
        </section>
      </main>

      <footer className="foot">
        <div className="wrap">
          <Brand />
          <span className="mute">Share a capped AI budget with a link. API keys only.</span>
        </div>
      </footer>
    </>
  );
}
