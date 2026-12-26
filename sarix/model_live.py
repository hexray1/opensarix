"""Sarix model live verify (Wave 3, lane 5): doctor + one tiny real call.

Purpose: the moment a provider key lands in the environment, ONE command
proves the model path end to end with real numbers -- latency (ms), token
counts, and a cost estimate -- instead of a claim.

    python3 -m sarix.model_live doctor    # no network, no spend
    python3 -m sarix.model_live verify    # doctor + exactly one tiny call
    python3 -m sarix.model_live live      # just the tiny call
    python3 -m sarix.model_live verify --json --budget-usd 0.01

Safety rails, in order:

- **Presence only.** Doctor reports each env var as present/absent. Key
  values are never printed, logged, returned, or put in any result dict;
  the single call reads the chosen key through the router's internal
  accessor straight into the auth header, and every error string is
  scrubbed of configured key values before it can surface. The Gemini
  key travels in the ``x-goog-api-key`` header, never in the URL.
- **Exactly one call, no fallback.** Unlike ``ModelRouter.complete``
  (which tries the next provider on failure), a verify run makes at most
  one network request to one chosen provider, so cost/latency numbers
  belong to exactly that provider/model.
- **Tiny by construction.** The prompt is fixed ("Reply with exactly:
  OK") and the output cap is hard-limited to 20 tokens
  (``max_tokens`` / ``maxOutputTokens`` / ``num_predict``). Asking for
  more is refused before any network request.
- **Budget cap first.** The worst-case estimate (prompt tokens + the
  full 20 output tokens at the ``sarix.meters`` rate table) must fit
  under the cap (default USD 0.01) or the call is blocked pre-network.
- **Cheapest configured provider wins**, by that same estimate, unless
  ``SARIX_PROVIDER`` sets an explicit order (user intent beats price)
  or ``--provider`` names one. Local Ollama (``OLLAMA_HOST``) counts as
  configured and costs 0.

Honesty: token counts come from the provider usage block when it sends
one (``tokens_source="provider-usage"``), otherwise they are local
~4-chars/token estimates. Cost is always an estimate from the meters
rate table, never provider billing -- a free-tier key may bill 0.

With no key configured the status is ``"key pending"``, no call is made,
and the result carries the exact command to run once a key exists.
Stdlib only (Python 3.12).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlsplit

from sarix.meters import CostMeter, estimate_tokens
from sarix.router import (
    _ENV_KEYS,
    _GEMINI_BASE,
    _OPENAI_COMPAT_URLS,
    ModelRouter,
    _normalize_provider_name,
)

__all__ = ["doctor", "live_call", "main", "verify"]

TINY_PROMPT = "Reply with exactly: OK"
MAX_OUTPUT_TOKENS = 20
DEFAULT_BUDGET_USD = 0.01
DEFAULT_TIMEOUT_S = 20.0
_PREVIEW_CHARS = 60
_VERIFY_COMMAND = "python3 -m sarix.model_live verify"


def _present(env: Mapping[str, str], name: str) -> bool:
    """True when env var ``name`` is set and non-blank (value never kept)."""
    value = env.get(name, "")
    return isinstance(value, str) and bool(value.strip())


def _endpoint_host(provider: str, model: str) -> str:
    """Public endpoint host for display; Ollama's host value stays private."""
    if provider in _OPENAI_COMPAT_URLS:
        return urlsplit(_OPENAI_COMPAT_URLS[provider]).netloc
    if provider == "gemini":
        return urlsplit(_GEMINI_BASE).netloc
    return "local (OLLAMA_HOST)"


def _choose_provider(
    router: ModelRouter,
    env: Mapping[str, str],
    meter: CostMeter,
    explicit: str | None,
    max_output_tokens: int,
) -> tuple[str | None, str]:
    """Pick the one provider to call, with the reason. (None, why) if none."""
    configured = router.available()
    if explicit is not None:
        name = _normalize_provider_name(explicit)
        if name is None:
            return None, f"anjaan provider: {explicit}"
        if name not in configured:
            return None, f"provider '{name}' configured nahi hai (key pending)"
        return name, "explicit --provider"
    if not configured:
        return None, "key pending"
    if _present(env, "SARIX_PROVIDER"):
        return configured[0], "SARIX_PROVIDER order"
    input_tokens = estimate_tokens(TINY_PROMPT)
    cheapest = min(
        configured,
        key=lambda p: meter.estimate_cost(
            p, router.model_for(p), input_tokens, max_output_tokens
        ),
    )
    return cheapest, "sabse sasta estimate (cheapest configured)"


def _plan(
    env: Mapping[str, str],
    explicit: str | None,
    budget_cap_usd: float,
    max_output_tokens: int,
) -> dict:
    """Shared doctor/live planning: presence, choice, budget pre-check."""
    router = ModelRouter(env=env)
    meter = CostMeter(budget_cap_usd=budget_cap_usd)
    keys_present = {var: _present(env, var) for var in _ENV_KEYS.values()}
    configured = router.available()
    chosen, reason = _choose_provider(
        router, env, meter, explicit, max_output_tokens
    )
    input_tokens = estimate_tokens(TINY_PROMPT)
    details = []
    for provider, var in _ENV_KEYS.items():
        model = router.model_for(provider)
        details.append(
            {
                "provider": provider,
                "env_var": var,
                "present": keys_present[var],
                "model": model,
                "endpoint_host": _endpoint_host(provider, model),
                "tiny_call_estimate_usd": meter.estimate_cost(
                    provider, model, input_tokens, max_output_tokens
                ),
            }
        )
    estimate = None
    if chosen is not None:
        estimate = meter.estimate_cost(
            chosen, router.model_for(chosen), input_tokens, max_output_tokens
        )
    return {
        "router": router,
        "meter": meter,
        "keys_present": keys_present,
        "providers_configured": configured,
        "provider_details": details,
        "chosen_provider": chosen,
        "chosen_reason": reason,
        "input_tokens_estimate": input_tokens,
        "estimate_usd": estimate,
        "within_budget": estimate is not None and not meter.would_exceed(estimate),
    }


def doctor(
    env: Mapping[str, str] | None = None,
    provider: str | None = None,
    budget_cap_usd: float = DEFAULT_BUDGET_USD,
    max_output_tokens: int = MAX_OUTPUT_TOKENS,
) -> dict:
    """No-network readiness check: presence, choice, budget, next command."""
    environ: Mapping[str, str] = os.environ if env is None else env
    plan = _plan(environ, provider, budget_cap_usd, max_output_tokens)
    ready = plan["chosen_provider"] is not None and plan["within_budget"]
    if plan["chosen_provider"] is None:
        status = "key pending" if not plan["providers_configured"] else "not-ready"
    elif not plan["within_budget"]:
        status = "budget-blocked"
    else:
        status = "ready"
    return {
        "status": status,
        "ready": ready,
        "live_call_made": False,
        "keys_present": plan["keys_present"],
        "providers_configured": plan["providers_configured"],
        "provider_details": plan["provider_details"],
        "chosen_provider": plan["chosen_provider"],
        "chosen_reason": plan["chosen_reason"],
        "tiny_call": {
            "prompt": TINY_PROMPT,
            "max_output_tokens": max_output_tokens,
            "input_tokens_estimate": plan["input_tokens_estimate"],
            "budget_cap_usd": budget_cap_usd,
            "worst_case_estimate_usd": plan["estimate_usd"],
            "within_budget": plan["within_budget"],
        },
        "next_command": _VERIFY_COMMAND,
        "note": (
            "key pending: NVIDIA_API_KEY / GEMINI_API_KEY / OPENAI_API_KEY / "
            "OPENROUTER_API_KEY / OLLAMA_HOST me se ek set karke "
            f"`{_VERIFY_COMMAND}` chalao"
            if status == "key pending"
            else f"ready: `{_VERIFY_COMMAND}` ek tiny live call karega"
            if ready
            else "ready nahi: chosen_reason / budget dekho"
        ),
    }


def _request_for(
    router: ModelRouter, provider: str, max_output_tokens: int
) -> urllib.request.Request:
    """Build the one tiny request. Key goes header-only, never into a URL."""
    model = router.model_for(provider)
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "Sarix/0.1.0",
    }
    if provider in _OPENAI_COMPAT_URLS:
        url = _OPENAI_COMPAT_URLS[provider]
        payload: dict[str, Any] = {
            "model": model,
            "messages": [{"role": "user", "content": TINY_PROMPT}],
            "temperature": 0,
            "max_tokens": max_output_tokens,
            "stream": False,
        }
        headers["Authorization"] = f"Bearer {router._configured_value(provider)}"
    elif provider == "gemini":
        url = f"{_GEMINI_BASE}/{model}:generateContent"
        payload = {
            "contents": [{"role": "user", "parts": [{"text": TINY_PROMPT}]}],
            "generationConfig": {
                "temperature": 0,
                "maxOutputTokens": max_output_tokens,
            },
        }
        headers["x-goog-api-key"] = router._configured_value("gemini")
    else:  # ollama, local; host value is config, not a secret
        host = router._configured_value("ollama").rstrip("/")
        if "://" not in host:
            host = f"http://{host}"
        url = host if host.endswith("/api/chat") else f"{host}/api/chat"
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": TINY_PROMPT}],
            "stream": False,
            "options": {"temperature": 0, "num_predict": max_output_tokens},
        }
    return urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )


def _parse_reply(provider: str, data: dict) -> tuple[str, int | None, int | None]:
    """(text, input_tokens, output_tokens); token counts None if unreported."""
    if provider in _OPENAI_COMPAT_URLS:
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise RuntimeError("jawab me choices/message/content nahi mila") from None
        if isinstance(content, list):
            content = "".join(
                part.get("text", "") for part in content if isinstance(part, dict)
            )
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        return (
            content if isinstance(content, str) else "",
            usage.get("prompt_tokens"),
            usage.get("completion_tokens"),
        )
    if provider == "gemini":
        try:
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(
                part.get("text", "") for part in parts if isinstance(part, dict)
            )
        except (KeyError, IndexError, TypeError):
            raise RuntimeError("jawab me candidates/content/parts nahi mila") from None
        usage = (
            data.get("usageMetadata")
            if isinstance(data.get("usageMetadata"), dict)
            else {}
        )
        return text, usage.get("promptTokenCount"), usage.get("candidatesTokenCount")
    message = data.get("message")
    text = ""
    if isinstance(message, dict) and isinstance(message.get("content"), str):
        text = message["content"]
    elif isinstance(data.get("response"), str):
        text = data["response"]
    else:
        raise RuntimeError("jawab me message/content nahi mila")
    return text, data.get("prompt_eval_count"), data.get("eval_count")


def live_call(
    env: Mapping[str, str] | None = None,
    provider: str | None = None,
    budget_cap_usd: float = DEFAULT_BUDGET_USD,
    max_output_tokens: int = MAX_OUTPUT_TOKENS,
    timeout: float = DEFAULT_TIMEOUT_S,
    opener: Callable[..., Any] | None = None,
    clock: Callable[[], float] = time.perf_counter,
) -> dict:
    """Exactly one tiny live call, or an honest no-call status.

    Statuses: ``live-ok``, ``live-failed``, ``key pending``,
    ``budget-blocked``, ``not-ready``. ``opener`` is injectable for
    tests (fake transport, fake key); production uses urllib.
    """
    environ: Mapping[str, str] = os.environ if env is None else env
    base = {
        "live": False,
        "ok": False,
        "live_call_made": False,
        "provider": None,
        "model": None,
        "latency_ms": None,
        "input_tokens": None,
        "output_tokens": None,
        "tokens_source": None,
        "cost_usd": None,
        "cost_is_estimate": True,
        "budget_cap_usd": budget_cap_usd,
        "max_output_tokens": max_output_tokens,
        "text_preview": "",
        "error": None,
    }
    if not 1 <= max_output_tokens <= MAX_OUTPUT_TOKENS:
        return {
            **base,
            "status": "not-ready",
            "error": (
                f"max_output_tokens 1..{MAX_OUTPUT_TOKENS} hi allowed hai "
                "(tiny-call hard cap); koi call nahi hua"
            ),
        }
    if budget_cap_usd < 0:
        return {**base, "status": "not-ready",
                "error": "budget_cap_usd negative nahi ho sakta; koi call nahi hua"}

    plan = _plan(environ, provider, budget_cap_usd, max_output_tokens)
    router: ModelRouter = plan["router"]
    chosen = plan["chosen_provider"]
    if chosen is None:
        status = "key pending" if not plan["providers_configured"] else "not-ready"
        return {
            **base,
            "status": status,
            "keys_present": plan["keys_present"],
            "providers_configured": plan["providers_configured"],
            "error": (
                "key pending: koi provider key set nahi; live call nahi hua. "
                f"Key set karke `{_VERIFY_COMMAND}` chalao"
                if status == "key pending"
                else f"{plan['chosen_reason']}; live call nahi hua"
            ),
        }
    model = router.model_for(chosen)
    base.update(provider=chosen, model=model,
                chosen_reason=plan["chosen_reason"],
                worst_case_estimate_usd=plan["estimate_usd"])
    if not plan["within_budget"]:
        return {
            **base,
            "status": "budget-blocked",
            "error": (
                f"budget cap block: worst-case estimate "
                f"${plan['estimate_usd']:.6f} > cap ${budget_cap_usd:.6f}; "
                "koi network call nahi hua"
            ),
        }

    open_fn = opener if opener is not None else urllib.request.urlopen
    start = clock()
    try:
        request = _request_for(router, chosen, max_output_tokens)
        with open_fn(request, timeout=timeout) as response:
            body = response.read()
        data = json.loads(body.decode("utf-8", "replace"))
        if not isinstance(data, dict):
            raise RuntimeError("provider ka jawab JSON object nahi tha")
        text, in_tokens, out_tokens = _parse_reply(chosen, data)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:300].strip()
        except Exception:
            detail = ""
        message = f"HTTP {exc.code} {exc.reason}".strip()
        if detail:
            message = f"{message}: {detail}"
        return _failed(base, router, chosen, model, plan, clock, start, message)
    except urllib.error.URLError as exc:
        return _failed(base, router, chosen, model, plan, clock, start,
                       f"network error: {exc.reason}")
    except TimeoutError:
        return _failed(base, router, chosen, model, plan, clock, start,
                       f"timeout ({timeout:g}s) ho gaya")
    except (ValueError, UnicodeDecodeError):
        return _failed(base, router, chosen, model, plan, clock, start,
                       "provider ne sahi JSON jawab nahi diya")
    except Exception as exc:  # sachha error, key-scrubbed in _failed
        return _failed(base, router, chosen, model, plan, clock, start, str(exc))

    latency_ms = max(0.0, (clock() - start) * 1000)
    if not text.strip():
        return _failed(base, router, chosen, model, plan, clock, start,
                       "khaali jawab aaya (empty response)", latency_ms)
    if isinstance(in_tokens, int) and isinstance(out_tokens, int):
        tokens_source = "provider-usage"
    else:
        in_tokens = plan["input_tokens_estimate"]
        out_tokens = estimate_tokens(text)
        tokens_source = "local-estimate"
    cost = plan["meter"].estimate_cost(chosen, model, in_tokens, out_tokens)
    preview = " ".join(text.split())[:_PREVIEW_CHARS]
    return {
        **base,
        "status": "live-ok",
        "live": True,
        "ok": True,
        "live_call_made": True,
        "latency_ms": round(latency_ms, 1),
        "input_tokens": in_tokens,
        "output_tokens": out_tokens,
        "tokens_source": tokens_source,
        "cost_usd": cost,
        "text_preview": preview,
    }


def _failed(base, router, provider, model, plan, clock, start, message,
            latency_ms=None):
    if latency_ms is None:
        latency_ms = max(0.0, (clock() - start) * 1000)
    return {
        **base,
        "status": "live-failed",
        "live": True,
        "live_call_made": True,
        "latency_ms": round(latency_ms, 1),
        "input_tokens": plan["input_tokens_estimate"],
        "output_tokens": 0,
        "tokens_source": "local-estimate",
        "cost_usd": plan["meter"].estimate_cost(
            provider, model, plan["input_tokens_estimate"], 0
        ),
        "error": router._scrub(str(message)),
    }


def verify(
    env: Mapping[str, str] | None = None,
    provider: str | None = None,
    budget_cap_usd: float = DEFAULT_BUDGET_USD,
    max_output_tokens: int = MAX_OUTPUT_TOKENS,
    timeout: float = DEFAULT_TIMEOUT_S,
    opener: Callable[..., Any] | None = None,
) -> dict:
    """Doctor + (when ready) the one tiny live call, in a single result."""
    report = doctor(env, provider, budget_cap_usd, max_output_tokens)
    result = live_call(
        env, provider, budget_cap_usd, max_output_tokens, timeout, opener
    )
    return {"doctor": report, "live": result, "status": result["status"],
            "ok": result["ok"]}


def _print_human(command: str, payload: dict) -> None:
    if command == "verify":
        _print_human("doctor", payload["doctor"])
        print()
        _print_human("live", payload["live"])
        return
    if command == "doctor":
        print(f"Sarix model doctor: {payload['status']}")
        for detail in payload["provider_details"]:
            mark = "present" if detail["present"] else "absent "
            print(
                f"  {detail['env_var']:<20} {mark}  {detail['provider']:<11} "
                f"model={detail['model']}  host={detail['endpoint_host']}  "
                f"tiny-est=${detail['tiny_call_estimate_usd']:.6f}"
            )
        tiny = payload["tiny_call"]
        print(
            f"  chosen={payload['chosen_provider']} ({payload['chosen_reason']})  "
            f"max_output_tokens={tiny['max_output_tokens']}  "
            f"budget_cap=${tiny['budget_cap_usd']:.6f}  "
            f"worst-case-est={tiny['worst_case_estimate_usd']}"
        )
        print(f"  {payload['note']}")
        return
    print(f"Sarix model live: {payload['status']}")
    if payload["live_call_made"]:
        print(
            f"  provider={payload['provider']} model={payload['model']} "
            f"latency_ms={payload['latency_ms']} "
            f"tokens={payload['input_tokens']}+{payload['output_tokens']} "
            f"({payload['tokens_source']}) "
            f"cost_est=${payload['cost_usd']:.6f}"
        )
        if payload["text_preview"]:
            print(f"  jawab (pehla hissa): {payload['text_preview']}")
    if payload["error"]:
        print(f"  {payload['error']}")


def main(
    argv: list[str] | None = None,
    env: Mapping[str, str] | None = None,
    opener: Callable[..., Any] | None = None,
) -> int:
    """CLI entry. Exit: 0 ok/ready, 2 key pending/blocked, 1 live-failed."""
    parser = argparse.ArgumentParser(
        prog="python3 -m sarix.model_live",
        description="Sarix model doctor + one tiny live verify call.",
    )
    parser.add_argument(
        "command", nargs="?", default="doctor",
        choices=("doctor", "live", "verify"),
        help="doctor = no network (default); live/verify = one tiny call",
    )
    parser.add_argument("--provider", default=None,
                        help="provider name (default: cheapest configured)")
    parser.add_argument("--budget-usd", type=float, default=DEFAULT_BUDGET_USD,
                        help=f"hard budget cap in USD (default {DEFAULT_BUDGET_USD})")
    parser.add_argument("--max-tokens", type=int, default=MAX_OUTPUT_TOKENS,
                        help=f"output token cap, 1..{MAX_OUTPUT_TOKENS}")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S)
    parser.add_argument("--json", action="store_true", help="JSON output")
    args = parser.parse_args(argv)

    if args.command == "doctor":
        payload: dict = doctor(env, args.provider, args.budget_usd, args.max_tokens)
        code = 0 if payload["ready"] else 2
    elif args.command == "live":
        payload = live_call(env, args.provider, args.budget_usd,
                            args.max_tokens, args.timeout, opener)
        code = 0 if payload["ok"] else 1 if payload["status"] == "live-failed" else 2
    else:
        payload = verify(env, args.provider, args.budget_usd,
                         args.max_tokens, args.timeout, opener)
        live = payload["live"]
        code = 0 if live["ok"] else 1 if live["status"] == "live-failed" else 2

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        _print_human(args.command, payload)
    return code


if __name__ == "__main__":
    sys.exit(main())
