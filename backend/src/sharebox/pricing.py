"""Model prices: matching a model name to a price, and turning tokens into micro-dollars.

CLI:
  python -m sharebox.pricing list
  python -m sharebox.pricing load [file.json]   (default: the bundled starting list; upserts)
"""

import asyncio
import json
import re
import sys
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from sharebox.models import ModelPrice

SEED_FILE = Path(__file__).parent / "data" / "model_prices.json"
MICRO = 1_000_000

# Version suffixes that still mean "the same model": dates, numbered revisions, -latest.
_SUFFIX = re.compile(r"^-(\d{4}-\d{2}-\d{2}|\d{8}|\d{3}|latest)$")


def model_matches(pattern: str, model: str) -> bool:
    """`claude-sonnet-4-5` matches itself and `claude-sonnet-4-5-20250929`, but not
    `claude-sonnet-4-5-something-else`. A trailing `*` is an explicit wildcard (`gpt-5*`)."""
    pattern, model = pattern.strip(), model.strip()
    if pattern.endswith("*"):
        return model.startswith(pattern[:-1])
    if model == pattern:
        return True
    return model.startswith(pattern) and bool(_SUFFIX.match(model[len(pattern):]))


@dataclass(frozen=True)
class Price:
    provider: str
    model: str
    input_per_m: int
    output_per_m: int
    cache_read_per_m: int
    cache_write_per_m: int
    long_threshold: int | None = None
    long_input_per_m: int | None = None
    long_output_per_m: int | None = None
    # Cache entries kept longer (Anthropic 1h, OpenAI 12h) cost more to write.
    cache_write_long_per_m: int | None = None

    @property
    def write_long(self) -> int:
        return self.cache_write_long_per_m or self.cache_write_per_m

    @classmethod
    def of(cls, row: ModelPrice) -> "Price":
        return cls(
            row.provider,
            row.model,
            row.input_per_m,
            row.output_per_m,
            row.cache_read_per_m if row.cache_read_per_m is not None else row.input_per_m,
            row.cache_write_per_m if row.cache_write_per_m is not None else row.input_per_m,
            row.long_threshold,
            row.long_input_per_m,
            row.long_output_per_m,
            row.cache_write_long_per_m,
        )

    def for_input(self, input_total: int) -> "Price":
        """The rates that apply to a request with this many input tokens (cached included)."""
        if not self.long_threshold or input_total <= self.long_threshold:
            return self
        li = self.long_input_per_m or self.input_per_m
        lo = self.long_output_per_m or self.output_per_m

        def scale(rate: int) -> int:
            return _ceil_div(rate * li, self.input_per_m) if self.input_per_m else rate

        return Price(self.provider, self.model, li, lo, scale(self.cache_read_per_m), scale(self.cache_write_per_m),
                     cache_write_long_per_m=scale(self.write_long))


def _ceil_div(a: int, b: int) -> int:
    return -(-a // b)


def cost_micro(p: Price, *, input_uncached: int, cache_read: int, cache_write: int, output: int,
               cache_write_long: int = 0) -> int:
    """Real cost of a finished request, rounded up to the next micro-dollar.
    `cache_write_long` is the part of `cache_write` kept for the longer time."""
    p = p.for_input(input_uncached + cache_read + cache_write)
    total = (
        input_uncached * p.input_per_m
        + cache_read * p.cache_read_per_m
        + (cache_write - cache_write_long) * p.cache_write_per_m
        + cache_write_long * p.write_long
        + output * p.output_per_m
    )
    return _ceil_div(total, MICRO)


def worst_case_micro(p: Price, *, input_tokens: int, max_output: int, long_cache: bool = False) -> int:
    """Upper bound before the request runs: every input token at the dearest input rate."""
    p = p.for_input(input_tokens)
    in_rate = max(p.input_per_m, p.cache_write_per_m, p.write_long if long_cache else 0)
    return _ceil_div(input_tokens * in_rate + max_output * p.output_per_m, MICRO)


async def find_price(db: AsyncSession, model: str, providers: list[str]) -> Price | None:
    """Price for `model` among the given providers. Exact names win, then the longest match."""
    rows = (await db.execute(select(ModelPrice).where(ModelPrice.provider.in_(providers)))).scalars()
    best: ModelPrice | None = None
    for row in rows:
        if row.model == model:
            return Price.of(row)
        if model_matches(row.model, model) and (best is None or len(row.model) > len(best.model)):
            best = row
    return Price.of(best) if best else None


async def priced_models(db: AsyncSession, providers: list[str]) -> list[tuple[str, str]]:
    rows = await db.execute(
        select(ModelPrice.provider, ModelPrice.model)
        .where(ModelPrice.provider.in_(providers))
        .order_by(ModelPrice.provider, ModelPrice.model)
    )
    return [(p, m) for p, m in rows]


def _usd_per_m(value) -> int:
    return int((Decimal(str(value)) * MICRO).to_integral_value())


def parse_seed(data: dict) -> list[dict]:
    out = []
    for item in data["prices"]:
        out.append(
            {
                "provider": item["provider"],
                "model": item["model"],
                "input_per_m": _usd_per_m(item["input"]),
                "output_per_m": _usd_per_m(item["output"]),
                "cache_read_per_m": _usd_per_m(item["cache_read"]) if "cache_read" in item else None,
                "cache_write_per_m": _usd_per_m(item["cache_write"]) if "cache_write" in item else None,
                "cache_write_long_per_m": _usd_per_m(item["cache_write_long"]) if "cache_write_long" in item else None,
                "long_threshold": int(item["long_threshold"]) if "long_threshold" in item else None,
                "long_input_per_m": _usd_per_m(item["long_input"]) if "long_input" in item else None,
                "long_output_per_m": _usd_per_m(item["long_output"]) if "long_output" in item else None,
            }
        )
    return out


async def upsert(db: AsyncSession, rows: list[dict]) -> None:
    for row in rows:
        stmt = insert(ModelPrice).values(**row)
        stmt = stmt.on_conflict_do_update(
            index_elements=["provider", "model"],
            set_={k: stmt.excluded[k] for k in row if k not in ("provider", "model")},
        )
        await db.execute(stmt)
    await db.commit()


async def remove(db: AsyncSession, models: list[dict]) -> None:
    """Drop models a price file lists as removed, so they are neither offered nor accepted."""
    for m in models:
        await db.execute(delete(ModelPrice).where(ModelPrice.provider == m["provider"], ModelPrice.model == m["model"]))
    await db.commit()


async def _main(argv: list[str]) -> int:
    from sharebox.db import get_session

    cmd = argv[0] if argv else "list"
    async for db in get_session():
        if cmd == "load":
            path = Path(argv[1]) if len(argv) > 1 else SEED_FILE
            data = json.loads(path.read_text(encoding="utf-8"))
            rows = parse_seed(data)
            await upsert(db, rows)
            await remove(db, data.get("removed", []))
            print(f"Loaded {len(rows)} prices from {path}")
        elif cmd == "list":
            for row in (await db.execute(select(ModelPrice).order_by(ModelPrice.provider, ModelPrice.model))).scalars():
                print(f"{row.provider:10} {row.model:28} in ${row.input_per_m / MICRO:>7.3f}/M  out ${row.output_per_m / MICRO:>7.3f}/M")
        else:
            print(__doc__)
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_main(sys.argv[1:])))
