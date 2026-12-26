"""Sarix meters (Wave 2, lane 8): cost, latency, call ledger, live verify.

Wraps ``sarix.router.ModelRouter`` without editing it:

- **Cost meter** -- per provider/model token rate table (USD per 1M
  tokens, input/output separately), cost estimate before a call, and a
  budget cap: a call whose estimate would push spend over the cap is
  blocked *before* any network request is made.
- **Latency meter** -- records per-call latency (ms) and reports
  count / mean / min / max / p50 / p95.
- **Call ledger** -- one entry per call: provider, model, token counts,
  cost, latency, ok flag, timestamp. Prompt text and API keys are
  *never* accepted by the ledger, so they can never be stored or leaked
  through it.

Honesty notes: the router returns only text (provider usage blocks are
discarded there), so token counts here are local estimates
(~4 chars/token) and costs are estimates from the rate table below --
not provider billing. Rates drift over time; override them via
``CostMeter(rates=...)`` when a provider changes pricing. Offline-rule
and local Ollama calls are costed at 0.

Secret hygiene: ``live_verify`` checks only whether a provider key env
var is present (non-blank). Key values are never returned, printed,
logged, or put in the ledger.

Stdlib only (Python 3.12).
"""

from __future__ import annotations

import json
import math
import os
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from sarix.router import ModelRouter

__all__ = [
    "BudgetExceeded",
    "CallLedger",
    "CostMeter",
    "DEFAULT_RATES",
    "LatencyMeter",
    "LedgerEntry",
    "MeteredRouter",
    "TokenRate",
    "estimate_tokens",
    "live_verify",
]

# Env vars whose *presence* (never value) enables a live verify call.
_LIVE_KEY_VARS = (
    "NVIDIA_API_KEY",
    "GEMINI_API_KEY",
    "OPENAI_API_KEY",
    "OPENROUTER_API_KEY",
)


@dataclass(frozen=True)
class TokenRate:
    """USD price per 1M tokens, input and output priced separately."""

    input_per_million: float
    output_per_million: float


# Estimate table for the router's default models (USD / 1M tokens).
# Lookup order: (provider, model) -> (provider, "*") -> ("*", "*").
# These are planning estimates, not a billing source of truth.
DEFAULT_RATES: dict[tuple[str, str], TokenRate] = {
    ("openai", "gpt-4o-mini"): TokenRate(0.15, 0.60),
    ("gemini", "gemini-2.0-flash-lite"): TokenRate(0.075, 0.30),
    ("nvidia", "meta/llama-3.1-8b-instruct"): TokenRate(0.10, 0.10),
    ("openrouter", "meta-llama/llama-3.1-8b-instruct"): TokenRate(0.02, 0.03),
    ("ollama", "*"): TokenRate(0.0, 0.0),
    ("offline-rule", "*"): TokenRate(0.0, 0.0),
    # Provider fallbacks for non-default models, then a global fallback.
    ("openai", "*"): TokenRate(0.50, 1.50),
    ("gemini", "*"): TokenRate(0.30, 1.20),
    ("nvidia", "*"): TokenRate(0.20, 0.20),
    ("openrouter", "*"): TokenRate(0.20, 0.60),
    ("*", "*"): TokenRate(0.50, 1.50),
}


def estimate_tokens(text: str) -> int:
    """Rough local token estimate (~4 chars/token); 0 for empty text."""
    if not isinstance(text, str) or not text:
        return 0
    return max(1, math.ceil(len(text) / 4))


class BudgetExceeded(Exception):
    """Raised when an estimated call cost would exceed the budget cap."""

    def __init__(self, estimate_usd: float, spent_usd: float, cap_usd: float) -> None:
        self.estimate_usd = estimate_usd
        self.spent_usd = spent_usd
        self.cap_usd = cap_usd
        super().__init__(
            f"budget cap exceed: estimate ${estimate_usd:.6f} + spent "
            f"${spent_usd:.6f} > cap ${cap_usd:.6f} -- call blocked"
        )


class CostMeter:
    """Rate table + spend tracking + optional hard budget cap (USD).

    ``budget_cap_usd=None`` means no cap (spend is still tracked).
    ``rates`` overrides/extends ``DEFAULT_RATES`` per (provider, model).
    """

    def __init__(
        self,
        budget_cap_usd: float | None = None,
        rates: Mapping[tuple[str, str], TokenRate] | None = None,
    ) -> None:
        if budget_cap_usd is not None and budget_cap_usd < 0:
            raise ValueError("budget_cap_usd negative nahi ho sakta")
        self.budget_cap_usd = budget_cap_usd
        self._rates = dict(DEFAULT_RATES)
        if rates:
            self._rates.update(rates)
        self.spent_usd = 0.0

    def rate_for(self, provider: str, model: str) -> TokenRate:
        for key in ((provider, model), (provider, "*"), ("*", "*")):
            if key in self._rates:
                return self._rates[key]
        return TokenRate(0.0, 0.0)  # unreachable while ("*","*") exists

    def estimate_cost(
        self, provider: str, model: str, input_tokens: int, output_tokens: int
    ) -> float:
        rate = self.rate_for(provider, model)
        return (
            max(0, input_tokens) * rate.input_per_million
            + max(0, output_tokens) * rate.output_per_million
        ) / 1_000_000

    @property
    def remaining_usd(self) -> float | None:
        if self.budget_cap_usd is None:
            return None
        return max(0.0, self.budget_cap_usd - self.spent_usd)

    @property
    def exceeded(self) -> bool:
        return (
            self.budget_cap_usd is not None
            and self.spent_usd > self.budget_cap_usd
        )

    def would_exceed(self, estimate_usd: float) -> bool:
        return (
            self.budget_cap_usd is not None
            and self.spent_usd + estimate_usd > self.budget_cap_usd
        )

    def ensure_within_budget(self, estimate_usd: float) -> None:
        """Raise BudgetExceeded if this estimate would cross the cap."""
        if self.would_exceed(estimate_usd):
            assert self.budget_cap_usd is not None
            raise BudgetExceeded(estimate_usd, self.spent_usd, self.budget_cap_usd)

    def charge(self, amount_usd: float) -> float:
        """Record actual (estimated) spend after a call; returns total."""
        self.spent_usd += max(0.0, amount_usd)
        return self.spent_usd


class LatencyMeter:
    """Per-call latency samples (milliseconds) with p50/p95 summary."""

    def __init__(self) -> None:
        self._samples_ms: list[float] = []

    def record(self, latency_ms: float) -> None:
        self._samples_ms.append(max(0.0, float(latency_ms)))

    @property
    def count(self) -> int:
        return len(self._samples_ms)

    def percentile(self, p: float) -> float | None:
        """Linear-interpolation percentile (p in 0..100); None if empty."""
        if not self._samples_ms:
            return None
        if not 0 <= p <= 100:
            raise ValueError("percentile 0..100 ke beech hona chahiye")
        ordered = sorted(self._samples_ms)
        if len(ordered) == 1:
            return ordered[0]
        rank = (p / 100) * (len(ordered) - 1)
        low = math.floor(rank)
        high = math.ceil(rank)
        if low == high:
            return ordered[int(rank)]
        return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)

    @property
    def p50_ms(self) -> float | None:
        return self.percentile(50)

    @property
    def p95_ms(self) -> float | None:
        return self.percentile(95)

    def summary(self) -> dict:
        if not self._samples_ms:
            return {"count": 0, "mean_ms": None, "min_ms": None,
                    "max_ms": None, "p50_ms": None, "p95_ms": None}
        return {
            "count": self.count,
            "mean_ms": sum(self._samples_ms) / self.count,
            "min_ms": min(self._samples_ms),
            "max_ms": max(self._samples_ms),
            "p50_ms": self.p50_ms,
            "p95_ms": self.p95_ms,
        }


@dataclass(frozen=True)
class LedgerEntry:
    """One metered call. Deliberately has no prompt/key/error-text field."""

    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_ms: float
    ok: bool
    ts: float = field(default_factory=time.time)

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def to_dict(self) -> dict:
        data = asdict(self)
        data["total_tokens"] = self.total_tokens
        return data


class CallLedger:
    """Append-only in-memory ledger; optional JSONL export."""

    def __init__(self) -> None:
        self._entries: list[LedgerEntry] = []

    def record(
        self,
        provider: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cost_usd: float,
        latency_ms: float,
        ok: bool,
    ) -> LedgerEntry:
        entry = LedgerEntry(
            provider=str(provider),
            model=str(model),
            input_tokens=max(0, int(input_tokens)),
            output_tokens=max(0, int(output_tokens)),
            cost_usd=max(0.0, float(cost_usd)),
            latency_ms=max(0.0, float(latency_ms)),
            ok=bool(ok),
        )
        self._entries.append(entry)
        return entry

    def entries(self) -> list[dict]:
        return [e.to_dict() for e in self._entries]

    def __len__(self) -> int:
        return len(self._entries)

    def totals(self) -> dict:
        by_provider: dict[str, dict] = {}
        for e in self._entries:
            bucket = by_provider.setdefault(
                e.provider, {"calls": 0, "ok": 0, "tokens": 0, "cost_usd": 0.0}
            )
            bucket["calls"] += 1
            bucket["ok"] += 1 if e.ok else 0
            bucket["tokens"] += e.total_tokens
            bucket["cost_usd"] += e.cost_usd
        return {
            "calls": len(self._entries),
            "ok": sum(1 for e in self._entries if e.ok),
            "failed": sum(1 for e in self._entries if not e.ok),
            "input_tokens": sum(e.input_tokens for e in self._entries),
            "output_tokens": sum(e.output_tokens for e in self._entries),
            "total_tokens": sum(e.total_tokens for e in self._entries),
            "cost_usd": sum(e.cost_usd for e in self._entries),
            "by_provider": by_provider,
        }

    def to_jsonl(self, path: str | Path) -> Path:
        """Write entries as JSON lines (ledger fields only, no secrets)."""
        target = Path(path)
        with target.open("w", encoding="utf-8") as fh:
            for entry in self.entries():
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return target


class MeteredRouter:
    """ModelRouter wrapper adding cost/latency metering + ledger.

    ``complete`` keeps the router's {ok, text, provider, error} contract
    and adds {model, input_tokens, output_tokens, cost_usd, latency_ms,
    budget_remaining_usd, blocked}. Token/cost figures are estimates
    (see module docstring). A budget-blocked call makes no network
    request and returns ok=False, blocked=True.
    """

    def __init__(
        self,
        router: ModelRouter | None = None,
        budget_cap_usd: float | None = None,
        rates: Mapping[tuple[str, str], TokenRate] | None = None,
        expected_output_tokens: int = 256,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self.router = router if router is not None else ModelRouter()
        self.cost = CostMeter(budget_cap_usd=budget_cap_usd, rates=rates)
        self.latency = LatencyMeter()
        self.ledger = CallLedger()
        self.expected_output_tokens = max(0, int(expected_output_tokens))
        self._clock = clock

    def _planned_provider_model(self) -> tuple[str, str]:
        providers = self.router.available()
        if not providers:
            return "offline-rule", "offline-rule"
        provider = providers[0]
        return provider, self.router.model_for(provider)

    def complete(self, prompt: str, system: str = "") -> dict:
        provider, model = self._planned_provider_model()
        input_tokens = estimate_tokens(prompt) + estimate_tokens(system)
        estimate = self.cost.estimate_cost(
            provider, model, input_tokens, self.expected_output_tokens
        )
        try:
            self.cost.ensure_within_budget(estimate)
        except BudgetExceeded as exc:
            self.ledger.record(provider, model, input_tokens, 0, 0.0, 0.0, False)
            return {
                "ok": False,
                "text": "",
                "provider": provider,
                "model": model,
                "error": str(exc),
                "blocked": True,
                "input_tokens": input_tokens,
                "output_tokens": 0,
                "cost_usd": 0.0,
                "latency_ms": 0.0,
                "budget_remaining_usd": self.cost.remaining_usd,
            }

        start = self._clock()
        result = self.router.complete(prompt, system)
        latency_ms = max(0.0, (self._clock() - start) * 1000)

        actual_provider = result.get("provider") or provider
        actual_model = (
            "offline-rule"
            if actual_provider == "offline-rule"
            else self.router.model_for(actual_provider)
        )
        output_tokens = estimate_tokens(result.get("text", ""))
        cost_usd = self.cost.estimate_cost(
            actual_provider, actual_model, input_tokens, output_tokens
        )
        self.cost.charge(cost_usd)
        self.latency.record(latency_ms)
        self.ledger.record(
            actual_provider, actual_model, input_tokens, output_tokens,
            cost_usd, latency_ms, bool(result.get("ok")),
        )
        return {
            **result,
            "model": actual_model,
            "blocked": False,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": cost_usd,
            "latency_ms": latency_ms,
            "budget_remaining_usd": self.cost.remaining_usd,
        }

    def summary(self) -> dict:
        return {
            "spent_usd": self.cost.spent_usd,
            "budget_cap_usd": self.cost.budget_cap_usd,
            "budget_remaining_usd": self.cost.remaining_usd,
            "latency": self.latency.summary(),
            "ledger": self.ledger.totals(),
        }


def live_verify(
    router: ModelRouter | None = None,
    env: Mapping[str, str] | None = None,
    budget_cap_usd: float | None = 0.01,
) -> dict:
    """One tiny live call through the router, if a key is configured.

    Presence check only: key values are never returned or logged. With
    no key env var set, returns status "key pending" and makes no call.
    ``env`` is injectable for tests (fake keys + fake opener); when a
    router is injected its own env/opener govern the actual call.
    """
    environ: Mapping[str, str] = os.environ if env is None else env
    present = [name for name in _LIVE_KEY_VARS if str(environ.get(name, "")).strip()]
    if not present:
        return {
            "status": "key pending",
            "live": False,
            "ok": False,
            "providers_configured": [],
            "error": (
                "key pending: NVIDIA_API_KEY / GEMINI_API_KEY / "
                "OPENAI_API_KEY / OPENROUTER_API_KEY me se koi set nahi; "
                "live call nahi hua"
            ),
        }

    metered = MeteredRouter(
        router=router if router is not None else ModelRouter(env=env),
        budget_cap_usd=budget_cap_usd,
        expected_output_tokens=16,
    )
    result = metered.complete("Reply with exactly: OK")
    return {
        "status": "live-ok" if result["ok"] else "live-failed",
        "live": True,
        "ok": bool(result["ok"]),
        "provider": result.get("provider"),
        "model": result.get("model"),
        "latency_ms": result.get("latency_ms"),
        "cost_usd": result.get("cost_usd"),
        "text_preview": (result.get("text") or "")[:80],
        "error": result.get("error"),
        "ledger": metered.ledger.entries(),
    }
