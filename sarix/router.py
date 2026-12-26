"""Sarix model router (Wave 1, lane 5).

Routes a prompt to the first configured model provider, falling back to
the next configured provider on failure, and finally to a deterministic
offline rule when nothing is configured.

Providers are configured purely through environment variables:

    NVIDIA_API_KEY      -> provider "nvidia"     (OpenAI-compatible)
    GEMINI_API_KEY      -> provider "gemini"     (Google Generative Language)
    OPENAI_API_KEY      -> provider "openai"     (OpenAI-compatible)
    OPENROUTER_API_KEY  -> provider "openrouter" (OpenAI-compatible)
    OLLAMA_HOST         -> provider "ollama"     (local Ollama, /api/chat)

Optional configuration:

    SARIX_PROVIDER        Provider order, e.g. "openai,nvidia" (a single
                          name also works). Listed providers are tried
                          first, in that order; any other configured
                          providers follow in the default order.
    SARIX_MODEL           Model name override for whichever provider runs.
    SARIX_NVIDIA_MODEL / SARIX_GEMINI_MODEL / SARIX_OPENAI_MODEL /
    SARIX_OPENROUTER_MODEL / SARIX_OLLAMA_MODEL
                          Per-provider model name override (wins over
                          SARIX_MODEL).

Defaults are deliberately light/small models ("chhota kaam, chhota
model"); set an override above when a bigger model is wanted.

Secret hygiene: key values are read from the environment at call time,
kept only in local variables, sent only in the auth header of the
request to that provider, and never printed, logged, stored on the
instance, included in repr/str, or echoed in results/errors (error text
is scrubbed of any configured key value before it is returned). The
Gemini key travels in the ``x-goog-api-key`` header, never in the URL.

Stdlib only (Python 3.12). Network calls use urllib with a 30s timeout.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any

__all__ = ["ModelRouter"]

# Default try-order when SARIX_PROVIDER does not say otherwise.
_DEFAULT_ORDER = ("nvidia", "gemini", "openai", "openrouter", "ollama")

# Env var that configures each provider. Values are secrets (except
# OLLAMA_HOST) and are never exposed by this module.
_ENV_KEYS = {
    "nvidia": "NVIDIA_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "openai": "OPENAI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "ollama": "OLLAMA_HOST",
}

# OpenAI-compatible chat-completions endpoints.
_OPENAI_COMPAT_URLS = {
    "nvidia": "https://integrate.api.nvidia.com/v1/chat/completions",
    "openai": "https://api.openai.com/v1/chat/completions",
    "openrouter": "https://openrouter.ai/api/v1/chat/completions",
}

_GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

# Light default models; override via SARIX_<PROVIDER>_MODEL / SARIX_MODEL.
_DEFAULT_MODELS = {
    "nvidia": "meta/llama-3.1-8b-instruct",
    "gemini": "gemini-2.0-flash-lite",
    "openai": "gpt-4o-mini",
    "openrouter": "meta-llama/llama-3.1-8b-instruct",
    "ollama": "llama3.2:3b",
}

# Friendly spellings accepted in SARIX_PROVIDER.
_ALIASES = {
    "nvidia": "nvidia",
    "nim": "nvidia",
    "nvidianim": "nvidia",
    "gemini": "gemini",
    "google": "gemini",
    "googlegemini": "gemini",
    "openai": "openai",
    "openrouter": "openrouter",
    "ollama": "ollama",
}

_MAX_TOKENS = 1024
_OFFLINE_SUMMARY_CHARS = 200


def _normalize_provider_name(raw: str) -> str | None:
    """Map a user-written provider name to a canonical name, or None."""
    squashed = "".join(ch for ch in raw.strip().lower() if ch.isalnum())
    return _ALIASES.get(squashed)


class ModelRouter:
    """Pick a configured model provider and complete a prompt with it.

    ``env`` may be a mapping used instead of ``os.environ`` (mainly for
    tests); when omitted, the live process environment is read on every
    call so newly set keys are picked up without rebuilding the router.
    ``timeout`` is the per-request network timeout in seconds (30s by
    default). ``opener`` is an injectable ``urlopen``-compatible callable
    (mainly for tests); it is never needed in normal use.
    """

    def __init__(
        self,
        env: Mapping[str, str] | None = None,
        timeout: float = 30.0,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        self._env = env
        self._timeout = float(timeout)
        self._opener = opener if opener is not None else urllib.request.urlopen

    # -- introspection (names only, never values) -------------------------

    def __repr__(self) -> str:
        return f"ModelRouter(providers={self.available()!r}, timeout={self._timeout!r})"

    __str__ = __repr__

    def _environ(self) -> Mapping[str, str]:
        return os.environ if self._env is None else self._env

    def _configured_value(self, provider: str) -> str:
        """Raw configured value for a provider ('' when unset/blank).

        Internal only: callers must never put the return value into a
        result, log line, or exception message.
        """
        value = self._environ().get(_ENV_KEYS[provider], "")
        return value.strip() if isinstance(value, str) else ""

    def available(self) -> list[str]:
        """Names of configured providers, in the order they will be tried.

        Only provider names are returned -- never key/host values. An
        empty list means no provider is configured and ``complete`` will
        use the offline rule.
        """
        configured = [p for p in _DEFAULT_ORDER if self._configured_value(p)]
        preferred: list[str] = []
        raw_order = self._environ().get("SARIX_PROVIDER", "")
        if isinstance(raw_order, str):
            for token in raw_order.replace(";", ",").split(","):
                name = _normalize_provider_name(token)
                if name is not None and name in configured and name not in preferred:
                    preferred.append(name)
        return preferred + [p for p in configured if p not in preferred]

    def model_for(self, provider: str) -> str:
        """Model name that would be used for ``provider`` (not a secret)."""
        name = _normalize_provider_name(provider) or provider
        env = self._environ()
        for var in (f"SARIX_{name.upper()}_MODEL", "SARIX_MODEL"):
            value = env.get(var, "")
            if isinstance(value, str) and value.strip():
                return value.strip()
        return _DEFAULT_MODELS.get(name, "")

    # -- completion --------------------------------------------------------

    def complete(self, prompt: str, system: str = "") -> dict:
        """Complete ``prompt``; returns {ok, text, provider, error}.

        Configured providers are tried in ``available()`` order; if one
        fails the next is tried. If every configured provider fails, the
        result is ``ok=False`` with a truthful (key-scrubbed) error. If
        no provider is configured, a deterministic offline-rule answer
        is returned with ``provider="offline-rule"``.
        """
        if not isinstance(prompt, str) or not prompt.strip():
            return {
                "ok": False,
                "text": "",
                "provider": "offline-rule",
                "error": "prompt khaali hai (empty prompt)",
            }
        system = system if isinstance(system, str) else ""

        providers = self.available()
        if not providers:
            return {
                "ok": True,
                "text": self._offline_text(prompt, system),
                "provider": "offline-rule",
                "error": None,
            }

        errors: list[str] = []
        for provider in providers:
            try:
                text = self._call_provider(provider, prompt, system)
            except Exception as exc:  # sachha error, key-scrubbed below
                errors.append(f"{provider}: {self._scrub(str(exc))}")
                continue
            if text.strip():
                return {"ok": True, "text": text, "provider": provider, "error": None}
            errors.append(f"{provider}: khaali jawab aaya (empty response)")

        return {
            "ok": False,
            "text": "",
            "provider": providers[-1],
            "error": "; ".join(errors) if errors else "koi provider jawab nahi de paya",
        }

    # -- offline rule --------------------------------------------------------

    @staticmethod
    def _offline_text(prompt: str, system: str) -> str:
        """Deterministic offline answer: same input, same output, always."""
        summary = " ".join(prompt.split())
        if len(summary) > _OFFLINE_SUMMARY_CHARS:
            summary = summary[: _OFFLINE_SUMMARY_CHARS - 1].rstrip() + "…"
        words = len(prompt.split())
        lines = [
            "Offline mode: koi model provider configured nahi hai "
            "(NVIDIA_API_KEY / GEMINI_API_KEY / OPENAI_API_KEY / "
            "OPENROUTER_API_KEY / OLLAMA_HOST me se koi set nahi), "
            "isliye asli model jawab nahi de sakta.",
            f"Task summary: {summary} ({words} shabd/words).",
        ]
        if system.strip():
            lines.append("System instruction offline mode me apply nahi hua.")
        lines.append(
            "Asli jawab ke liye upar wale env vars me se ek set karke dobara chalao."
        )
        return "\n".join(lines)

    # -- provider calls ------------------------------------------------------

    def _scrub(self, text: str) -> str:
        """Remove any configured secret value from ``text``."""
        for provider in _DEFAULT_ORDER:
            if provider == "ollama":
                continue  # host is not a secret
            value = self._configured_value(provider)
            if value:
                text = text.replace(value, "[redacted]")
        return text

    def _call_provider(self, provider: str, prompt: str, system: str) -> str:
        if provider in _OPENAI_COMPAT_URLS:
            return self._call_openai_compat(provider, prompt, system)
        if provider == "gemini":
            return self._call_gemini(prompt, system)
        if provider == "ollama":
            return self._call_ollama(prompt, system)
        raise ValueError(f"anjaan provider: {provider}")

    @staticmethod
    def _messages(prompt: str, system: str) -> list[dict]:
        messages = []
        if system.strip():
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        return messages

    def _post_json(self, url: str, payload: dict, headers: dict) -> dict:
        """POST JSON and return the parsed JSON object; raise on failure."""
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "Sarix/0.1.0",
                **headers,
            },
            method="POST",
        )
        try:
            with self._opener(request, timeout=self._timeout) as response:
                body = response.read()
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:500].strip()
            except Exception:
                detail = ""
            message = f"HTTP {exc.code} {exc.reason}".strip()
            if detail:
                message = f"{message}: {detail}"
            raise RuntimeError(message) from None
        except urllib.error.URLError as exc:
            raise RuntimeError(f"network error: {exc.reason}") from None
        except TimeoutError:
            raise RuntimeError(f"timeout ({self._timeout:g}s) ho gaya") from None

        try:
            data = json.loads(body.decode("utf-8", "replace"))
        except (ValueError, UnicodeDecodeError):
            raise RuntimeError("provider ne sahi JSON jawab nahi diya") from None
        if not isinstance(data, dict):
            raise RuntimeError("provider ka jawab JSON object nahi tha")
        return data

    def _call_openai_compat(self, provider: str, prompt: str, system: str) -> str:
        payload = {
            "model": self.model_for(provider),
            "messages": self._messages(prompt, system),
            "temperature": 0.2,
            "max_tokens": _MAX_TOKENS,
            "stream": False,
        }
        headers = {"Authorization": f"Bearer {self._configured_value(provider)}"}
        data = self._post_json(_OPENAI_COMPAT_URLS[provider], payload, headers)
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise RuntimeError(
                f"jawab me choices/message/content nahi mila: {str(data)[:300]}"
            ) from None
        if isinstance(content, list):  # content-parts style reply
            content = "".join(
                part.get("text", "") for part in content if isinstance(part, dict)
            )
        if not isinstance(content, str):
            raise RuntimeError("jawab ka content text nahi tha")
        return content

    def _call_gemini(self, prompt: str, system: str) -> str:
        model = self.model_for("gemini")
        payload: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.2,
                "maxOutputTokens": _MAX_TOKENS,
            },
        }
        if system.strip():
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        # Key in header only -- never in the URL (URLs end up in logs).
        headers = {"x-goog-api-key": self._configured_value("gemini")}
        data = self._post_json(f"{_GEMINI_BASE}/{model}:generateContent", payload, headers)
        try:
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(part.get("text", "") for part in parts if isinstance(part, dict))
        except (KeyError, IndexError, TypeError):
            feedback = data.get("promptFeedback") if isinstance(data, dict) else None
            raise RuntimeError(
                f"jawab me candidates/content/parts nahi mila"
                + (f" (promptFeedback: {feedback})" if feedback else "")
            ) from None
        return text

    def _call_ollama(self, prompt: str, system: str) -> str:
        host = self._configured_value("ollama").rstrip("/")
        if "://" not in host:
            host = f"http://{host}"
        url = host if host.endswith("/api/chat") else f"{host}/api/chat"
        payload = {
            "model": self.model_for("ollama"),
            "messages": self._messages(prompt, system),
            "stream": False,
            "options": {"temperature": 0.2, "num_predict": _MAX_TOKENS},
        }
        data = self._post_json(url, payload, {})
        message = data.get("message")
        if isinstance(message, dict) and isinstance(message.get("content"), str):
            return message["content"]
        if isinstance(data.get("response"), str):  # older /api/generate shape
            return data["response"]
        raise RuntimeError("jawab me message/content nahi mila")
