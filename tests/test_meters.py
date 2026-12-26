"""Wave 2 lane 8 tests: sarix/meters.py (cost/latency/ledger/live-verify).

No real network and no real keys: provider calls go through a fake
opener injected into ModelRouter, with an obviously-fake key, proving
the meters record provider/model/tokens/cost/latency/ok while the key
and the prompt never land in the ledger or any result.
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sarix.meters import (  # noqa: E402
    BudgetExceeded,
    CallLedger,
    CostMeter,
    LatencyMeter,
    MeteredRouter,
    TokenRate,
    estimate_tokens,
    live_verify,
)
from sarix.router import ModelRouter  # noqa: E402

FAKE_KEY = "fake-openai-key-0003"
SECRET_PROMPT = "mera-gupt-prompt-xyzzy"


class FakeResponse:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeOpener:
    """Counts calls; always replies with a fixed OpenAI-style payload."""

    def __init__(self, text="OK"):
        self.text = text
        self.calls = 0

    def __call__(self, request, timeout=None):
        self.calls += 1
        return FakeResponse(
            {"choices": [{"message": {"role": "assistant", "content": self.text}}]}
        )


def fake_router(opener, env=None):
    return ModelRouter(env=env or {"OPENAI_API_KEY": FAKE_KEY}, opener=opener)


class TestCostMeter(unittest.TestCase):
    def test_known_model_estimate(self):
        meter = CostMeter()
        # gpt-4o-mini: $0.15 in / $0.60 out per 1M.
        cost = meter.estimate_cost("openai", "gpt-4o-mini", 1_000_000, 1_000_000)
        self.assertAlmostEqual(cost, 0.75)

    def test_unknown_model_falls_back(self):
        meter = CostMeter()
        cost = meter.estimate_cost("openai", "some-future-model", 1_000_000, 0)
        self.assertAlmostEqual(cost, 0.50)  # provider fallback input rate
        cost = meter.estimate_cost("unknown-provider", "x", 0, 1_000_000)
        self.assertAlmostEqual(cost, 1.50)  # global fallback output rate

    def test_offline_and_ollama_are_free(self):
        meter = CostMeter()
        self.assertEqual(meter.estimate_cost("offline-rule", "offline-rule", 10**6, 10**6), 0.0)
        self.assertEqual(meter.estimate_cost("ollama", "llama3.2:3b", 10**6, 10**6), 0.0)

    def test_rate_override(self):
        meter = CostMeter(rates={("openai", "gpt-4o-mini"): TokenRate(1.0, 2.0)})
        self.assertAlmostEqual(
            meter.estimate_cost("openai", "gpt-4o-mini", 1_000_000, 1_000_000), 3.0
        )

    def test_budget_cap_blocks_and_tracks(self):
        meter = CostMeter(budget_cap_usd=0.001)
        meter.ensure_within_budget(0.0005)  # under cap: no raise
        with self.assertRaises(BudgetExceeded):
            meter.ensure_within_budget(0.002)
        meter.charge(0.0008)
        self.assertAlmostEqual(meter.remaining_usd, 0.0002)
        with self.assertRaises(BudgetExceeded):
            meter.ensure_within_budget(0.0003)  # spent + estimate > cap

    def test_no_cap_never_blocks(self):
        meter = CostMeter()
        meter.ensure_within_budget(10**9)
        self.assertIsNone(meter.remaining_usd)

    def test_estimate_tokens(self):
        self.assertEqual(estimate_tokens(""), 0)
        self.assertEqual(estimate_tokens("abcd"), 1)
        self.assertEqual(estimate_tokens("a" * 41), 11)


class TestLatencyMeter(unittest.TestCase):
    def test_empty_summary_is_none_not_zero(self):
        summary = LatencyMeter().summary()
        self.assertEqual(summary["count"], 0)
        self.assertIsNone(summary["p50_ms"])
        self.assertIsNone(summary["p95_ms"])

    def test_p50_p95_known_samples(self):
        meter = LatencyMeter()
        for ms in range(1, 101):  # 1..100 ms
            meter.record(ms)
        self.assertEqual(meter.count, 100)
        self.assertAlmostEqual(meter.p50_ms, 50.5)
        self.assertAlmostEqual(meter.p95_ms, 95.05)
        summary = meter.summary()
        self.assertAlmostEqual(summary["mean_ms"], 50.5)
        self.assertEqual(summary["min_ms"], 1)
        self.assertEqual(summary["max_ms"], 100)

    def test_single_sample(self):
        meter = LatencyMeter()
        meter.record(42)
        self.assertEqual(meter.p50_ms, 42)
        self.assertEqual(meter.p95_ms, 42)


class TestLedger(unittest.TestCase):
    def test_record_totals_and_no_secret_fields(self):
        ledger = CallLedger()
        ledger.record("openai", "gpt-4o-mini", 100, 50, 0.001, 120.0, True)
        ledger.record("openai", "gpt-4o-mini", 10, 0, 0.0001, 30.0, False)
        totals = ledger.totals()
        self.assertEqual(totals["calls"], 2)
        self.assertEqual(totals["ok"], 1)
        self.assertEqual(totals["failed"], 1)
        self.assertEqual(totals["total_tokens"], 160)
        self.assertAlmostEqual(totals["cost_usd"], 0.0011)
        self.assertEqual(totals["by_provider"]["openai"]["calls"], 2)
        for entry in ledger.entries():
            self.assertEqual(
                set(entry),
                {"provider", "model", "input_tokens", "output_tokens",
                 "total_tokens", "cost_usd", "latency_ms", "ok", "ts"},
            )


class TestMeteredRouterFakeOpener(unittest.TestCase):
    def test_fake_call_is_metered_and_ledgered(self):
        opener = FakeOpener(text="OK jawab")
        metered = MeteredRouter(router=fake_router(opener))
        result = metered.complete(SECRET_PROMPT)
        self.assertTrue(result["ok"])
        self.assertFalse(result["blocked"])
        self.assertEqual(result["provider"], "openai")
        self.assertEqual(result["model"], "gpt-4o-mini")
        self.assertGreater(result["input_tokens"], 0)
        self.assertGreater(result["output_tokens"], 0)
        self.assertGreater(result["cost_usd"], 0)
        self.assertGreaterEqual(result["latency_ms"], 0)
        self.assertEqual(opener.calls, 1)
        # Ledger + summary carry numbers only -- no key, no prompt.
        blob = json.dumps(metered.ledger.entries()) + json.dumps(metered.summary())
        self.assertNotIn(FAKE_KEY, blob)
        self.assertNotIn(SECRET_PROMPT, blob)
        entry = metered.ledger.entries()[0]
        self.assertEqual(entry["provider"], "openai")
        self.assertTrue(entry["ok"])
        self.assertEqual(metered.latency.count, 1)
        self.assertAlmostEqual(metered.cost.spent_usd, result["cost_usd"])

    def test_budget_cap_blocks_before_network(self):
        opener = FakeOpener()
        metered = MeteredRouter(router=fake_router(opener), budget_cap_usd=0.0)
        result = metered.complete("hello")
        self.assertFalse(result["ok"])
        self.assertTrue(result["blocked"])
        self.assertIn("budget cap", result["error"])
        self.assertEqual(opener.calls, 0)  # network tak gaya hi nahi
        self.assertEqual(metered.ledger.totals()["failed"], 1)
        self.assertEqual(metered.cost.spent_usd, 0.0)

    def test_offline_call_costs_zero(self):
        metered = MeteredRouter(router=ModelRouter(env={}))
        result = metered.complete("kuch kaam karo")
        self.assertTrue(result["ok"])
        self.assertEqual(result["provider"], "offline-rule")
        self.assertEqual(result["cost_usd"], 0.0)
        self.assertEqual(metered.ledger.entries()[0]["provider"], "offline-rule")


class TestLiveVerify(unittest.TestCase):
    def test_no_key_is_key_pending_and_no_call(self):
        opener = FakeOpener()
        result = live_verify(router=fake_router(opener, env={}), env={})
        self.assertEqual(result["status"], "key pending")
        self.assertFalse(result["live"])
        self.assertEqual(opener.calls, 0)

    def test_fake_key_fake_opener_live_ok_no_key_leak(self):
        opener = FakeOpener(text="OK")
        env = {"OPENAI_API_KEY": FAKE_KEY}
        result = live_verify(router=fake_router(opener, env=env), env=env)
        self.assertEqual(result["status"], "live-ok")
        self.assertTrue(result["live"])
        self.assertEqual(result["provider"], "openai")
        self.assertEqual(opener.calls, 1)
        self.assertNotIn(FAKE_KEY, json.dumps(result))


if __name__ == "__main__":
    unittest.main()
