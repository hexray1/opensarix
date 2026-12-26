"""Wave 3 lane 5 tests: sarix/model_live.py (doctor + one tiny live call).

No real network and no real keys: every call goes through a fake opener
with an obviously-fake key, proving the whole raasta -- presence check,
cheapest-provider choice, budget cap before network, 20-token hard cap,
latency/cost numbers, usage parsing -- while the key never lands in any
result, error, or URL. The real environment on 26 Dec 2026 had no key
configured ("key pending"); these tests are the fake-opener proof that
the first real key needs exactly one command.
"""

import io
import json
import sys
import unittest
import urllib.error
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sarix.model_live import doctor, live_call, main, verify  # noqa: E402

FAKE_KEY = "fake-lane5-key-0005"


class FakeResponse:
    def __init__(self, payload):
        self._body = (
            payload if isinstance(payload, bytes)
            else json.dumps(payload).encode("utf-8")
        )

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeOpener:
    """Records every request; replies with a fixed payload or raises."""

    def __init__(self, payload=None, error=None):
        self.payload = payload
        self.error = error
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return FakeResponse(self.payload)

    @property
    def calls(self):
        return len(self.requests)

    def last_payload(self):
        return json.loads(self.requests[-1].data.decode("utf-8"))


OPENAI_OK = {
    "choices": [{"message": {"role": "assistant", "content": "OK"}}],
    "usage": {"prompt_tokens": 11, "completion_tokens": 1},
}


class TestDoctor(unittest.TestCase):
    def test_no_key_is_key_pending_and_no_call(self):
        report = doctor(env={})
        self.assertEqual(report["status"], "key pending")
        self.assertFalse(report["ready"])
        self.assertFalse(report["live_call_made"])
        self.assertEqual(
            report["keys_present"],
            {
                "NVIDIA_API_KEY": False,
                "GEMINI_API_KEY": False,
                "OPENAI_API_KEY": False,
                "OPENROUTER_API_KEY": False,
                "OLLAMA_HOST": False,
            },
        )
        self.assertIsNone(report["chosen_provider"])
        self.assertIn("model_live verify", report["next_command"])

    def test_blank_key_counts_absent(self):
        report = doctor(env={"OPENAI_API_KEY": "   "})
        self.assertEqual(report["status"], "key pending")
        self.assertFalse(report["keys_present"]["OPENAI_API_KEY"])

    def test_ready_with_key_and_presence_only(self):
        report = doctor(env={"OPENAI_API_KEY": FAKE_KEY})
        self.assertEqual(report["status"], "ready")
        self.assertTrue(report["ready"])
        self.assertEqual(report["chosen_provider"], "openai")
        self.assertTrue(report["tiny_call"]["within_budget"])
        self.assertEqual(report["tiny_call"]["max_output_tokens"], 20)
        self.assertNotIn(FAKE_KEY, json.dumps(report))

    def test_cheapest_configured_provider_wins(self):
        env = {"OPENAI_API_KEY": FAKE_KEY, "OPENROUTER_API_KEY": FAKE_KEY}
        report = doctor(env=env)
        # OpenRouter llama-3.1-8b estimate < gpt-4o-mini estimate.
        self.assertEqual(report["chosen_provider"], "openrouter")
        self.assertIn("sasta", report["chosen_reason"])

    def test_sarix_provider_order_beats_price(self):
        env = {
            "OPENAI_API_KEY": FAKE_KEY,
            "OPENROUTER_API_KEY": FAKE_KEY,
            "SARIX_PROVIDER": "openai",
        }
        report = doctor(env=env)
        self.assertEqual(report["chosen_provider"], "openai")
        self.assertIn("SARIX_PROVIDER", report["chosen_reason"])

    def test_ollama_counts_configured_and_free(self):
        report = doctor(env={"OLLAMA_HOST": "localhost:11434"})
        self.assertEqual(report["status"], "ready")
        self.assertEqual(report["chosen_provider"], "ollama")
        self.assertEqual(report["tiny_call"]["worst_case_estimate_usd"], 0.0)
        # Host value itself is not echoed.
        self.assertNotIn("11434", json.dumps(report))

    def test_tiny_budget_blocks_in_doctor(self):
        report = doctor(env={"OPENAI_API_KEY": FAKE_KEY}, budget_cap_usd=0.0)
        self.assertEqual(report["status"], "budget-blocked")
        self.assertFalse(report["ready"])


class TestLiveCall(unittest.TestCase):
    def test_no_key_makes_no_network_call(self):
        opener = FakeOpener(OPENAI_OK)
        result = live_call(env={}, opener=opener)
        self.assertEqual(result["status"], "key pending")
        self.assertFalse(result["live_call_made"])
        self.assertEqual(opener.calls, 0)

    def test_openai_tiny_call_numbers_and_cap(self):
        opener = FakeOpener(OPENAI_OK)
        result = live_call(env={"OPENAI_API_KEY": FAKE_KEY}, opener=opener)
        self.assertEqual(result["status"], "live-ok")
        self.assertTrue(result["ok"])
        self.assertEqual(opener.calls, 1)  # exactly one call, no fallback
        payload = opener.last_payload()
        self.assertEqual(payload["max_tokens"], 20)
        self.assertEqual(payload["model"], "gpt-4o-mini")
        request = opener.requests[-1]
        self.assertEqual(
            request.get_header("Authorization"), f"Bearer {FAKE_KEY}"
        )
        self.assertNotIn(FAKE_KEY, request.full_url)
        self.assertEqual(result["provider"], "openai")
        self.assertIsNotNone(result["latency_ms"])
        self.assertGreaterEqual(result["latency_ms"], 0)
        self.assertEqual(result["input_tokens"], 11)   # provider usage
        self.assertEqual(result["output_tokens"], 1)
        self.assertEqual(result["tokens_source"], "provider-usage")
        # 11*$0.15 + 1*$0.60 per 1M.
        self.assertAlmostEqual(result["cost_usd"], (11 * 0.15 + 0.60) / 1e6)
        self.assertTrue(result["cost_is_estimate"])
        self.assertEqual(result["text_preview"], "OK")
        self.assertNotIn(FAKE_KEY, json.dumps(result))

    def test_preview_is_only_first_small_part(self):
        payload = {
            "choices": [{"message": {"content": "shabd " * 100}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 20},
        }
        result = live_call(
            env={"OPENAI_API_KEY": FAKE_KEY}, opener=FakeOpener(payload)
        )
        self.assertLessEqual(len(result["text_preview"]), 60)

    def test_missing_usage_falls_back_to_local_estimate(self):
        payload = {"choices": [{"message": {"content": "OK"}}]}
        result = live_call(
            env={"OPENAI_API_KEY": FAKE_KEY}, opener=FakeOpener(payload)
        )
        self.assertEqual(result["status"], "live-ok")
        self.assertEqual(result["tokens_source"], "local-estimate")
        self.assertGreater(result["input_tokens"], 0)
        self.assertGreater(result["output_tokens"], 0)

    def test_gemini_key_in_header_never_url(self):
        payload = {
            "candidates": [{"content": {"parts": [{"text": "OK"}]}}],
            "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 1},
        }
        opener = FakeOpener(payload)
        result = live_call(env={"GEMINI_API_KEY": FAKE_KEY}, opener=opener)
        self.assertEqual(result["status"], "live-ok")
        self.assertEqual(result["provider"], "gemini")
        self.assertEqual(opener.last_payload()["generationConfig"]
                         ["maxOutputTokens"], 20)
        request = opener.requests[-1]
        self.assertEqual(request.get_header("X-goog-api-key"), FAKE_KEY)
        self.assertNotIn(FAKE_KEY, request.full_url)
        self.assertNotIn("key=", request.full_url)
        self.assertEqual(result["input_tokens"], 7)
        self.assertNotIn(FAKE_KEY, json.dumps(result))

    def test_ollama_tiny_call_costs_zero(self):
        payload = {
            "message": {"role": "assistant", "content": "OK"},
            "prompt_eval_count": 9,
            "eval_count": 1,
        }
        opener = FakeOpener(payload)
        result = live_call(env={"OLLAMA_HOST": "localhost:11434"}, opener=opener)
        self.assertEqual(result["status"], "live-ok")
        self.assertEqual(result["cost_usd"], 0.0)
        self.assertEqual(opener.last_payload()["options"]["num_predict"], 20)
        self.assertTrue(opener.requests[-1].full_url.endswith("/api/chat"))

    def test_budget_cap_blocks_before_network(self):
        opener = FakeOpener(OPENAI_OK)
        result = live_call(
            env={"OPENAI_API_KEY": FAKE_KEY},
            budget_cap_usd=0.0,
            opener=opener,
        )
        self.assertEqual(result["status"], "budget-blocked")
        self.assertFalse(result["live_call_made"])
        self.assertEqual(opener.calls, 0)

    def test_max_tokens_over_20_refused_before_network(self):
        opener = FakeOpener(OPENAI_OK)
        result = live_call(
            env={"OPENAI_API_KEY": FAKE_KEY},
            max_output_tokens=21,
            opener=opener,
        )
        self.assertEqual(result["status"], "not-ready")
        self.assertEqual(opener.calls, 0)

    def test_explicit_unconfigured_provider_makes_no_call(self):
        opener = FakeOpener(OPENAI_OK)
        result = live_call(
            env={"OPENAI_API_KEY": FAKE_KEY}, provider="nvidia", opener=opener
        )
        self.assertEqual(result["status"], "not-ready")
        self.assertEqual(opener.calls, 0)

    def test_http_error_is_scrubbed_of_key(self):
        error = urllib.error.HTTPError(
            url="https://api.openai.com/v1/chat/completions",
            code=401,
            msg="Unauthorized",
            hdrs=None,
            fp=io.BytesIO(f"bad key {FAKE_KEY} rejected".encode("utf-8")),
        )
        result = live_call(
            env={"OPENAI_API_KEY": FAKE_KEY}, opener=FakeOpener(error=error)
        )
        self.assertEqual(result["status"], "live-failed")
        self.assertTrue(result["live_call_made"])
        self.assertIn("401", result["error"])
        self.assertNotIn(FAKE_KEY, json.dumps(result))
        self.assertIn("[redacted]", result["error"])

    def test_network_error_is_live_failed_not_crash(self):
        opener = FakeOpener(error=urllib.error.URLError("dns fail"))
        result = live_call(env={"OPENAI_API_KEY": FAKE_KEY}, opener=opener)
        self.assertEqual(result["status"], "live-failed")
        self.assertIn("network error", result["error"])
        self.assertIsNotNone(result["latency_ms"])

    def test_empty_reply_is_live_failed(self):
        payload = {"choices": [{"message": {"content": "  "}}]}
        result = live_call(
            env={"OPENAI_API_KEY": FAKE_KEY}, opener=FakeOpener(payload)
        )
        self.assertEqual(result["status"], "live-failed")


class TestVerifyAndCli(unittest.TestCase):
    def test_verify_combines_doctor_and_live(self):
        opener = FakeOpener(OPENAI_OK)
        result = verify(env={"OPENAI_API_KEY": FAKE_KEY}, opener=opener)
        self.assertEqual(result["status"], "live-ok")
        self.assertTrue(result["ok"])
        self.assertEqual(result["doctor"]["status"], "ready")
        self.assertEqual(opener.calls, 1)
        self.assertNotIn(FAKE_KEY, json.dumps(result))

    def test_verify_key_pending_makes_no_call(self):
        opener = FakeOpener(OPENAI_OK)
        result = verify(env={}, opener=opener)
        self.assertEqual(result["status"], "key pending")
        self.assertEqual(opener.calls, 0)

    def test_cli_doctor_key_pending_exit_2_json(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(["doctor", "--json"], env={})
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out.getvalue())["status"], "key pending")

    def test_cli_verify_fake_live_exit_0(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(
                ["verify", "--json"],
                env={"OPENAI_API_KEY": FAKE_KEY},
                opener=FakeOpener(OPENAI_OK),
            )
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["live"]["status"], "live-ok")
        self.assertNotIn(FAKE_KEY, out.getvalue())

    def test_cli_default_is_doctor_no_network(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = main([], env={"OPENAI_API_KEY": FAKE_KEY})
        self.assertEqual(code, 0)
        self.assertIn("ready", out.getvalue())
        self.assertNotIn(FAKE_KEY, out.getvalue())


if __name__ == "__main__":
    unittest.main()
