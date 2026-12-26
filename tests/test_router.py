"""Lane 5 tests: sarix/router.py ModelRouter.

No network: provider calls are exercised through a fake opener injected
into ModelRouter, so nothing here ever leaves the machine. Fake keys are
obviously-fake strings used only to prove values never leak.
"""

import io
import json
import sys
import unittest
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sarix.router import ModelRouter  # noqa: E402

FAKE_NVIDIA = "fake-nvidia-key-0001"
FAKE_GEMINI = "fake-gemini-key-0002"
FAKE_OPENAI = "fake-openai-key-0003"
FAKE_OPENROUTER = "fake-openrouter-key-0004"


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
    """Records requests and replies from a URL-substring -> payload map.

    A payload may also be an exception instance, which is raised instead.
    """

    def __init__(self, replies):
        self.replies = replies
        self.requests = []  # list of (url, headers dict, payload dict, timeout)

    def __call__(self, request, timeout=None):
        payload = json.loads(request.data.decode("utf-8"))
        headers = {k.lower(): v for k, v in request.header_items()}
        self.requests.append((request.full_url, headers, payload, timeout))
        for marker, reply in self.replies.items():
            if marker in request.full_url:
                if isinstance(reply, Exception):
                    raise reply
                return FakeResponse(reply)
        raise AssertionError(f"unexpected URL in test: {request.full_url}")


def openai_style_reply(text):
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


class TestAvailable(unittest.TestCase):
    def test_empty_env_available_is_empty(self):
        self.assertEqual(ModelRouter(env={}).available(), [])

    def test_blank_values_do_not_count(self):
        router = ModelRouter(env={"NVIDIA_API_KEY": "   ", "OLLAMA_HOST": ""})
        self.assertEqual(router.available(), [])

    def test_fake_keys_give_names_only_no_value_leak(self):
        router = ModelRouter(
            env={
                "NVIDIA_API_KEY": FAKE_NVIDIA,
                "GEMINI_API_KEY": FAKE_GEMINI,
                "OPENAI_API_KEY": FAKE_OPENAI,
                "OPENROUTER_API_KEY": FAKE_OPENROUTER,
                "OLLAMA_HOST": "http://localhost:11434",
            }
        )
        names = router.available()
        self.assertEqual(
            names, ["nvidia", "gemini", "openai", "openrouter", "ollama"]
        )
        for surface in (str(names), repr(router), str(router)):
            for secret in (FAKE_NVIDIA, FAKE_GEMINI, FAKE_OPENAI, FAKE_OPENROUTER):
                self.assertNotIn(secret, surface)

    def test_provider_order_from_env(self):
        router = ModelRouter(
            env={
                "NVIDIA_API_KEY": FAKE_NVIDIA,
                "OPENAI_API_KEY": FAKE_OPENAI,
                "GEMINI_API_KEY": FAKE_GEMINI,
                "SARIX_PROVIDER": "openai, nvidia",
            }
        )
        # Listed providers first in that order; the rest follow default order.
        self.assertEqual(router.available(), ["openai", "nvidia", "gemini"])

    def test_provider_order_single_alias_and_unknown_ignored(self):
        router = ModelRouter(
            env={
                "GEMINI_API_KEY": FAKE_GEMINI,
                "OPENAI_API_KEY": FAKE_OPENAI,
                "SARIX_PROVIDER": "google, koi-unknown-provider",
            }
        )
        self.assertEqual(router.available(), ["gemini", "openai"])


class TestOfflineRule(unittest.TestCase):
    def test_offline_answer_without_key(self):
        result = ModelRouter(env={}).complete("report file dhundho aur summary do")
        self.assertEqual(set(result), {"ok", "text", "provider", "error"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["provider"], "offline-rule")
        self.assertIsNone(result["error"])
        self.assertIn("offline", result["text"].lower())
        self.assertIn("report file dhundho", result["text"])  # task summary

    def test_offline_answer_is_deterministic(self):
        router = ModelRouter(env={})
        first = router.complete("ek hi task", system="chhota jawab do")
        second = router.complete("ek hi task", system="chhota jawab do")
        self.assertEqual(first, second)

    def test_empty_prompt_is_honest_error(self):
        result = ModelRouter(env={}).complete("   ")
        self.assertFalse(result["ok"])
        self.assertEqual(result["text"], "")
        self.assertIn("khaali", result["error"])


class TestProviderCallsWithFakeOpener(unittest.TestCase):
    def test_openai_compatible_call_nvidia(self):
        opener = FakeOpener(
            {"integrate.api.nvidia.com": openai_style_reply("namaste jawab")}
        )
        router = ModelRouter(env={"NVIDIA_API_KEY": FAKE_NVIDIA}, opener=opener)
        result = router.complete("hello bolo", system="chhota jawab do")

        self.assertTrue(result["ok"])
        self.assertEqual(result["provider"], "nvidia")
        self.assertEqual(result["text"], "namaste jawab")
        self.assertIsNone(result["error"])
        self.assertNotIn(FAKE_NVIDIA, str(result))

        url, headers, payload, timeout = opener.requests[0]
        self.assertEqual(
            url, "https://integrate.api.nvidia.com/v1/chat/completions"
        )
        self.assertEqual(headers["authorization"], f"Bearer {FAKE_NVIDIA}")
        self.assertEqual(timeout, 30.0)
        # Light default model + system/user messages, in order.
        self.assertEqual(payload["model"], "meta/llama-3.1-8b-instruct")
        self.assertEqual(
            payload["messages"],
            [
                {"role": "system", "content": "chhota jawab do"},
                {"role": "user", "content": "hello bolo"},
            ],
        )

    def test_model_override_env_wins(self):
        opener = FakeOpener({"api.openai.com": openai_style_reply("ok")})
        router = ModelRouter(
            env={
                "OPENAI_API_KEY": FAKE_OPENAI,
                "SARIX_MODEL": "generic-model",
                "SARIX_OPENAI_MODEL": "specific-model",
            },
            opener=opener,
        )
        self.assertTrue(router.complete("hi")["ok"])
        self.assertEqual(opener.requests[0][2]["model"], "specific-model")

        opener2 = FakeOpener({"api.openai.com": openai_style_reply("ok")})
        router2 = ModelRouter(
            env={"OPENAI_API_KEY": FAKE_OPENAI, "SARIX_MODEL": "generic-model"},
            opener=opener2,
        )
        self.assertTrue(router2.complete("hi")["ok"])
        self.assertEqual(opener2.requests[0][2]["model"], "generic-model")

    def test_gemini_key_in_header_never_in_url(self):
        opener = FakeOpener(
            {
                "generativelanguage.googleapis.com": {
                    "candidates": [
                        {"content": {"parts": [{"text": "gemini "}, {"text": "jawab"}]}}
                    ]
                }
            }
        )
        router = ModelRouter(env={"GEMINI_API_KEY": FAKE_GEMINI}, opener=opener)
        result = router.complete("hello", system="system text")

        self.assertTrue(result["ok"])
        self.assertEqual(result["provider"], "gemini")
        self.assertEqual(result["text"], "gemini jawab")
        url, headers, payload, _timeout = opener.requests[0]
        self.assertIn(":generateContent", url)
        self.assertNotIn(FAKE_GEMINI, url)
        self.assertEqual(headers["x-goog-api-key"], FAKE_GEMINI)
        self.assertEqual(
            payload["systemInstruction"], {"parts": [{"text": "system text"}]}
        )
        self.assertNotIn(FAKE_GEMINI, str(result))

    def test_ollama_host_without_scheme(self):
        opener = FakeOpener(
            {"localhost:11434": {"message": {"role": "assistant", "content": "local jawab"}}}
        )
        router = ModelRouter(env={"OLLAMA_HOST": "localhost:11434"}, opener=opener)
        result = router.complete("hello")

        self.assertTrue(result["ok"])
        self.assertEqual(result["provider"], "ollama")
        self.assertEqual(result["text"], "local jawab")
        url, headers, payload, _timeout = opener.requests[0]
        self.assertEqual(url, "http://localhost:11434/api/chat")
        self.assertNotIn("authorization", headers)
        self.assertEqual(payload["model"], "llama3.2:3b")
        self.assertFalse(payload["stream"])

    def test_fallback_to_next_provider_on_http_error(self):
        http_error = urllib.error.HTTPError(
            url="https://integrate.api.nvidia.com/v1/chat/completions",
            code=500,
            msg="Internal Server Error",
            hdrs=None,
            fp=io.BytesIO(b"server phat gaya"),
        )
        opener = FakeOpener(
            {
                "integrate.api.nvidia.com": http_error,
                "api.openai.com": openai_style_reply("dusra provider jawab"),
            }
        )
        router = ModelRouter(
            env={"NVIDIA_API_KEY": FAKE_NVIDIA, "OPENAI_API_KEY": FAKE_OPENAI},
            opener=opener,
        )
        result = router.complete("hello")
        self.assertTrue(result["ok"])
        self.assertEqual(result["provider"], "openai")
        self.assertEqual(result["text"], "dusra provider jawab")
        self.assertEqual(len(opener.requests), 2)

    def test_all_providers_fail_honest_error_and_no_key_leak(self):
        # Even if a provider echoes the key back in its error body, the
        # returned error must have it scrubbed out.
        http_error = urllib.error.HTTPError(
            url="https://openrouter.ai/api/v1/chat/completions",
            code=401,
            msg="Unauthorized",
            hdrs=None,
            fp=io.BytesIO(f"bad key {FAKE_OPENROUTER}".encode("utf-8")),
        )
        opener = FakeOpener({"openrouter.ai": http_error})
        router = ModelRouter(
            env={"OPENROUTER_API_KEY": FAKE_OPENROUTER}, opener=opener
        )
        result = router.complete("hello")

        self.assertFalse(result["ok"])
        self.assertEqual(result["provider"], "openrouter")
        self.assertEqual(result["text"], "")
        self.assertIn("HTTP 401", result["error"])
        self.assertIn("[redacted]", result["error"])
        self.assertNotIn(FAKE_OPENROUTER, str(result))


if __name__ == "__main__":
    unittest.main()
