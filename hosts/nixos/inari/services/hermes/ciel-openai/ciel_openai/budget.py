"""Prices, upper bounds and the spend ledger, all in integer micro-dollars (µ$).

Every paid call reserves its worst-case cost first, inside one SQLite
transaction taken with BEGIN IMMEDIATE, so concurrent callers are serialized
and the reservations can never add up past an allocation. A reservation is
settled with the measured cost only when the response proves it; any doubt
charges the whole reservation. Anything unexpected in the ledger or the
prices freezes spending instead of guessing.
"""

import datetime as dt
import sqlite3
from pathlib import Path

CATEGORIES = ("news", "voice", "docs", "embedding", "experiments")
PHASES = ("initial", "monthly")
# µ$ per million units. Units: tokens for text and embeddings, characters for
# tts-1, minutes (per one unit, not per million) for Whisper.
PRICE_KEYS = (
    "text_input_per_mtok",
    "text_output_per_mtok",
    "tts_per_mchar",
    "embed_per_mtok",
    "transcribe_per_minute",
)
# A price above these is a typo (a dollar figure written as µ$ per token, an
# extra zero); refuse it rather than spend against it.
PRICE_CEILING = {
    "text_input_per_mtok": 5_000_000,
    "text_output_per_mtok": 20_000_000,
    "tts_per_mchar": 50_000_000,
    "embed_per_mtok": 1_000_000,
    "transcribe_per_minute": 50_000,
}
PRICE_MAX_AGE_DAYS = 90
SCHEMA = 1


class BudgetError(Exception):
    """Spending refused: bad state, bad prices or no allocation left."""


class LedgerFrozen(BudgetError):
    pass


class BudgetExceeded(BudgetError):
    pass


def ceil_div(a: int, b: int) -> int:
    return -(-a // b)


def is_count(value) -> bool:
    return type(value) is int and value >= 0


def check_prices(prices: dict, verified_on: str, today: dt.date) -> dict:
    if set(prices) != set(PRICE_KEYS):
        raise BudgetError(f"prices must name exactly {', '.join(PRICE_KEYS)}")
    for key in PRICE_KEYS:
        value = prices[key]
        if type(value) is not int or not 0 < value <= PRICE_CEILING[key]:
            raise BudgetError(
                f"price {key}={value!r} is not a plausible integer µ$ rate"
            )
    try:
        checked = dt.date.fromisoformat(verified_on)
    except (TypeError, ValueError):
        raise BudgetError("pricing verification date is missing or malformed") from None
    if not 0 <= (today - checked).days <= PRICE_MAX_AGE_DAYS:
        raise BudgetError(
            f"prices verified on {verified_on} are older than {PRICE_MAX_AGE_DAYS} days or in the future"
        )
    return prices


def check_allocations(budgets: dict, phase: str) -> dict:
    if phase not in PHASES:
        raise BudgetError(f"unknown budget phase {phase!r}")
    current = budgets.get(phase)
    if not isinstance(current, dict) or set(current) != {"total", *CATEGORIES}:
        raise BudgetError(
            f"allocations for {phase} must give total and {', '.join(CATEGORIES)}"
        )
    if not all(type(v) is int and v >= 0 for v in current.values()):
        raise BudgetError("allocations must be non-negative integers (µ$)")
    if sum(current[c] for c in CATEGORIES) != current["total"]:
        raise BudgetError("category allocations do not add up to the total")
    return current


# {{{ Upper bounds
def text_bound(
    prices: dict, input_bytes: int, max_output_tokens: int, overhead_tokens: int
) -> int:
    # A byte-level BPE token covers at least one byte, so the UTF-8 length of
    # everything sent bounds the input tokens; overhead covers message framing.
    input_tokens = input_bytes + overhead_tokens
    return ceil_div(input_tokens * prices["text_input_per_mtok"], 10**6) + ceil_div(
        max_output_tokens * prices["text_output_per_mtok"], 10**6
    )


def text_cost(prices: dict, usage) -> int | None:
    if not isinstance(usage, dict):
        return None
    tokens_in, tokens_out = usage.get("input_tokens"), usage.get("output_tokens")
    if not (is_count(tokens_in) and is_count(tokens_out)):
        return None
    return ceil_div(tokens_in * prices["text_input_per_mtok"], 10**6) + ceil_div(
        tokens_out * prices["text_output_per_mtok"], 10**6
    )


def embed_bound(prices: dict, texts: list[str]) -> int:
    return ceil_div(
        sum(len(t.encode()) for t in texts) * prices["embed_per_mtok"], 10**6
    )


def embed_cost(prices: dict, usage) -> int | None:
    tokens = usage.get("prompt_tokens") if isinstance(usage, dict) else None
    return (
        ceil_div(tokens * prices["embed_per_mtok"], 10**6) if is_count(tokens) else None
    )


def tts_bound(prices: dict, text: str) -> int:
    # UTF-8 bytes >= characters, whichever way OpenAI counts them.
    return ceil_div(len(text.encode()) * prices["tts_per_mchar"], 10**6)


def transcribe_bound(prices: dict, seconds: float) -> int:
    # The pricing page does not say how minutes round, so a started minute
    # counts whole.
    return (
        max(1, ceil_div(int(seconds * 1000), 60_000)) * prices["transcribe_per_minute"]
    )


# }}}


class Ledger:
    def __init__(
        self, path: Path, budgets: dict, phase: str, max_call: int, today=None
    ):
        self.path = Path(path)
        self.phase = phase
        self.allocation = check_allocations(budgets, phase)
        if type(max_call) is not int or max_call <= 0:
            raise BudgetError("per-call cap must be a positive integer (µ$)")
        self.max_call = max_call
        self.now = today or (lambda: dt.datetime.now(dt.UTC))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # executescript commits on its own, so this runs outside _Tx.
        db = sqlite3.connect(self.path, timeout=30)
        try:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS reservations(
                  id INTEGER PRIMARY KEY,
                  period TEXT NOT NULL,
                  category TEXT NOT NULL,
                  amount INTEGER NOT NULL CHECK(amount > 0),
                  state TEXT NOT NULL CHECK(state IN ('reserved','settled','released')),
                  charged INTEGER CHECK(charged >= 0),
                  detail TEXT NOT NULL,
                  created_at TEXT NOT NULL,
                  closed_at TEXT
                );
                INSERT OR IGNORE INTO meta VALUES('schema', '1');
                """
            )
        finally:
            db.close()

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.execute("PRAGMA busy_timeout=30000")
        return _Tx(db)

    def period(self) -> str:
        # OpenAI's spend limits reset monthly; a calendar month in UTC.
        return "initial" if self.phase == "initial" else self.now().strftime("%Y-%m")

    def _verify(self, db) -> None:
        frozen = db.execute("SELECT value FROM meta WHERE key='frozen'").fetchone()
        if frozen:
            raise LedgerFrozen(f"ledger frozen: {frozen[0]}")
        if db.execute("SELECT value FROM meta WHERE key='schema'").fetchone() != (
            str(SCHEMA),
        ):
            raise LedgerFrozen("ledger schema unknown")
        if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise LedgerFrozen("ledger failed its integrity check")
        placeholders = ",".join("?" * len(CATEGORIES))
        bad = db.execute(
            f"""SELECT count(*) FROM reservations WHERE category NOT IN ({placeholders})
               OR (state='settled' AND charged IS NULL)
               OR (state!='settled' AND charged IS NOT NULL)""",
            CATEGORIES,
        ).fetchone()[0]
        if bad:
            raise LedgerFrozen("ledger holds rows it could not have written")

    def _used(self, db, period: str, category: str) -> int:
        return db.execute(
            """SELECT coalesce(sum(CASE state WHEN 'reserved' THEN amount
                                              WHEN 'settled' THEN charged ELSE 0 END), 0)
               FROM reservations WHERE period=? AND category=?""",
            (period, category),
        ).fetchone()[0]

    def reserve(self, category: str, amount: int, detail: str) -> int:
        if category not in CATEGORIES:
            raise BudgetError(f"unknown category {category!r}")
        if type(amount) is not int or amount <= 0:
            raise BudgetError("reservation must be a positive integer (µ$)")
        if amount > self.max_call:
            raise BudgetExceeded(
                f"one call may reserve at most {self.max_call} µ$, this needs {amount}"
            )
        with self._connect() as db:
            self._verify(db)
            period = self.period()
            used = self._used(db, period, category)
            left = self.allocation[category] - used
            if amount > left:
                raise BudgetExceeded(
                    f"{category}: needs {amount} µ$, {max(left, 0)} µ$ left in {period}"
                )
            return db.execute(
                "INSERT INTO reservations(period,category,amount,state,detail,created_at) VALUES(?,?,?,?,?,?)",
                (
                    period,
                    category,
                    amount,
                    "reserved",
                    detail[:200],
                    self.now().isoformat(),
                ),
            ).lastrowid

    def _close(self, rid: int, state: str, charged) -> None:
        with self._connect() as db:
            row = db.execute(
                "SELECT amount, state FROM reservations WHERE id=?", (rid,)
            ).fetchone()
            if row is None or row[1] != "reserved":
                db.execute(
                    "INSERT OR REPLACE INTO meta VALUES('frozen', ?)",
                    (f"reservation {rid} closed twice",),
                )
                return
            db.execute(
                "UPDATE reservations SET state=?, charged=?, closed_at=? WHERE id=?",
                (state, charged, self.now().isoformat(), rid),
            )
            if charged is not None and charged > row[0]:
                # The bound was wrong. Keep the true figure and stop spending
                # until a human looks at why.
                db.execute(
                    "INSERT OR REPLACE INTO meta VALUES('frozen', ?)",
                    (
                        f"reservation {rid} cost {charged} µ$, above its bound of {row[0]}",
                    ),
                )

    def settle(self, rid: int, charged: int) -> None:
        if not is_count(charged):
            raise BudgetError("settled cost must be a non-negative integer")
        self._close(rid, "settled", charged)

    def release(self, rid: int) -> None:
        self._close(rid, "released", None)

    def status(self) -> dict:
        with self._connect() as db:
            try:
                self._verify(db)
                frozen = None
            except LedgerFrozen as exc:
                frozen = str(exc)
            period = self.period()
            used = {c: self._used(db, period, c) for c in CATEGORIES}
        return {
            "phase": self.phase,
            "period": period,
            "frozen": frozen,
            "allocation_microusd": dict(self.allocation),
            "used_microusd": used,
            "left_microusd": {c: self.allocation[c] - used[c] for c in CATEGORIES},
        }


class _Tx:
    """BEGIN IMMEDIATE ... COMMIT, ROLLBACK on error, then close."""

    def __init__(self, db):
        self.db = db

    def __enter__(self):
        self.db.execute("BEGIN IMMEDIATE")
        return self.db

    def __exit__(self, kind, *_):
        try:
            self.db.execute("ROLLBACK" if kind else "COMMIT")
        finally:
            self.db.close()
