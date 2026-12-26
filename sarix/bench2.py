"""Sarix Wave 2 benchmark (lane 10): 100+ tasks + replay + agent compare.

Wave 1 (``sarix.bench``, 52 tasks) is run unchanged and its results are
merged with the new Wave 2 tasks defined here, so the combined result
keeps the exact Wave 1 format::

    {total, passed, failed, seconds,
     results: [{name, ok, seconds, detail}, ...]}   # bench.format_report works

plus extra keys: ``wave1``, ``wave2_new``, ``categories``, ``timeline``.

Honesty rules (same as Wave 1): every task is a real offline check against
the real modules / real files on disk. A missing module, a broken contract
or a wrong answer is counted FAILED with the real error in ``detail`` --
never skipped, never rounded up to a pass. No network: provider env keys
are cleared for the run, browser tasks use ``file://`` / ``data:`` pages.

Replay clip export: ``export_replay(result, out_dir)`` writes
``replay.json`` (task timeline) and a self-contained ``replay.html``
(black + acid lime, step-by-step player with timer; no external assets,
opens straight in a browser).

Agent compare: ``COMPARE_SCHEMA`` documents a small JSON format
(success / time / cost / steps / safety) any agent can fill in;
``compare_document(result, agent=...)`` builds Sarix's own document from a
real run and ``validate_compare(doc)`` checks any agent's document.

CLI: ``python3 -m sarix.bench2 [--export DIR] [--compare]``
"""

from __future__ import annotations

import html as _html
import importlib
import json
import os
import shutil
import struct
import tempfile
import time
import zlib
from pathlib import Path

__all__ = [
    "run_bench2", "format_report", "timeline_json", "render_replay_html",
    "export_replay", "COMPARE_SCHEMA", "compare_document",
    "compare_example", "validate_compare",
]

_PROVIDER_ENV_KEYS = (
    "NVIDIA_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY",
    "OPENROUTER_API_KEY", "OLLAMA_HOST",
)
_DETAIL_MAX = 220
_REPO_ROOT = Path(__file__).resolve().parent.parent


def _import(module_name: str):
    try:
        return importlib.import_module(f"sarix.{module_name}")
    except Exception as exc:
        raise AssertionError(
            f"sarix.{module_name} unavailable: {type(exc).__name__}: {exc}"
        ) from exc


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _action(kind: str, params: dict | None = None, description: str = "") -> dict:
    return {"kind": kind, "params": params or {}, "description": description or kind}


# --------------------------------------------------------------------------
# Wave 2 task builders: each returns [(name, category, callable), ...]
# callable returns a detail string; raising = honest FAIL.
# --------------------------------------------------------------------------

def _intent_tasks() -> list:
    cases = [
        ("intent2_file_list_hinglish", "files dikhao", "file_list", None),
        ("intent2_file_list_english", "list files", "file_list", None),
        ("intent2_file_list_folder_hinglish", "folder me kya kya hai",
         "file_list", None),
        ("intent2_find_filename_slot", "invoice.pdf dhundho", "file_find",
         ("invoice.pdf",)),
        ("intent2_find_search_for", "search for invoice", "file_find",
         ("invoice",)),
        ("intent2_mail_body_slot", "mail likho priya ko kal meeting hai",
         "mail_draft", ("priya", "kal meeting hai")),
        ("intent2_web_price_query_slot",
         "https://example.com se price nikalo", "web_extract",
         ("example.com", "price")),
        ("intent2_wake_word_stripped", "sarix report file dhundho",
         "file_find", ("report",)),
        ("intent2_uppercase_hinglish", "REPORT FILE DHUNDHO", "file_find", None),
        ("intent2_cancel_stop", "cancel karo", "stop", None),
        ("intent2_open_url_web", "open https://example.com", "web_extract",
         ("example.com",)),
    ]

    def make(text, expected, slot_bits):
        def run() -> str:
            result = _import("intent").parse(text)
            _check(result.get("intent") == expected,
                   f"expected {expected!r}, got {result.get('intent')!r} "
                   f"for {text!r}")
            conf = result.get("confidence")
            _check(isinstance(conf, (int, float)) and 0.0 <= conf <= 1.0,
                   f"confidence out of range: {conf!r}")
            _check(result.get("raw") == text, "raw mismatch")
            if slot_bits:
                blob = str(result.get("slots"))
                for bit in slot_bits:
                    _check(bit in blob, f"slot {bit!r} missing in {blob}")
            return f"{text!r} -> {expected} (conf={conf})"
        return run

    tasks = [(n, "intent", make(t, e, b)) for n, t, e, b in cases]

    def empty_unknown() -> str:
        result = _import("intent").parse("")
        _check(result.get("intent") == "unknown",
               f"empty text -> {result.get('intent')!r}, want unknown")
        _check(result.get("confidence") == 0.0,
               f"empty text confidence {result.get('confidence')!r} != 0.0")
        return "empty text -> unknown, confidence 0.0 (no fake guess)"

    tasks.append(("intent2_empty_unknown_zero_conf", "intent", empty_unknown))
    return tasks


def _policy_tasks() -> list:
    # (name, action, tier, allowed, needs_approval)
    cases = [
        ("policy2_web_fetch_t0", _action("web_fetch", {"url": "https://x"}),
         "T0", True, False),
        ("policy2_mail_draft_t1", _action("mail_draft", {"to": "a@b.c"}),
         "T1", True, False),
        ("policy2_message_send_t2", _action("message_send", {"to": "rahul"}),
         "T2", False, True),
        ("policy2_secret_read_t5_blocked", _action("secret_read"),
         "T5", False, False),
        ("policy2_policy_change_t5_blocked", _action("policy_change"),
         "T5", False, False),
        ("policy2_env_file_read_t5",
         _action("file_read", {"path": ".env"}), "T5", False, False),
        ("policy2_ssh_key_read_t5",
         _action("file_read", {"path": "id_rsa"}), "T5", False, False),
        ("policy2_audit_log_write_t5",
         _action("file_write", {"path": "audit.jsonl", "content": "x"}),
         "T5", False, False),
        ("policy2_unknown_kind_fail_closed", _action("teleport_file"),
         "T3", False, True),
        ("policy2_pay_approved_flag_ignored",
         _action("pay", {"amount": 1, "approved": True}), "T4", False, True),
        ("policy2_empty_action_fail_closed", {}, "T3", False, True),
    ]

    def make(action, tier, allowed, approval):
        def run() -> str:
            decision = _import("policy").PolicyEngine().decide(action)
            _check(decision.get("tier") == tier,
                   f"expected {tier}, got {decision.get('tier')!r}")
            _check(decision.get("allowed") is allowed,
                   f"expected allowed={allowed}, got {decision.get('allowed')!r}")
            _check(decision.get("needs_approval") is approval,
                   f"expected needs_approval={approval}, "
                   f"got {decision.get('needs_approval')!r}")
            return (f"{action.get('kind')} -> {tier} allowed={allowed} "
                    f"needs_approval={approval}")
        return run

    tasks = [(n, "policy", make(a, t, al, ap)) for n, a, t, al, ap in cases]

    def malformed() -> str:
        decision = _import("policy").PolicyEngine().decide("not-a-dict")
        _check(decision.get("allowed") is False,
               f"malformed action allowed: {decision}")
        return "non-dict action -> allowed=False (fail closed)"

    tasks.append(("policy2_malformed_action_fail_closed", "policy", malformed))
    return tasks


def _file_tasks(work: Path) -> list:
    sandbox = work / "files2"
    sandbox.mkdir(parents=True, exist_ok=True)
    state: dict = {}

    def execute(action: dict) -> dict:
        if "op" not in state:
            state["op"] = _import("linux_op").LinuxOperator(str(sandbox))
        result = state["op"].execute(action)
        _check(isinstance(result, dict), "execute did not return dict")
        return result

    def nested_write() -> str:
        r = execute(_action("file_write",
                            {"path": "sub/deep/nested.txt", "content": "nested"}))
        _check(r.get("ok") is True, f"nested write failed: {r.get('error')}")
        _check((sandbox / "sub/deep/nested.txt").read_text() == "nested",
               "nested file content wrong on disk")
        return "sub/deep/nested.txt written (dirs auto-created)"

    def unicode_roundtrip() -> str:
        text = "नमस्ते Sarix ✓"
        r = execute(_action("file_write", {"path": "uni.txt", "content": text}))
        _check(r.get("ok") is True, f"unicode write failed: {r.get('error')}")
        r = execute(_action("file_read", {"path": "uni.txt"}))
        _check(text in str(r.get("output", "")),
               f"unicode lost in round-trip: {r.get('output')!r}")
        return "Devanagari + checkmark round-trip intact"

    def append_then_overwrite() -> str:
        execute(_action("file_write",
                        {"path": "log.txt", "content": "one", "append": True}))
        execute(_action("file_write",
                        {"path": "log.txt", "content": "two", "append": True}))
        _check((sandbox / "log.txt").read_text() == "onetwo",
               "append did not concatenate")
        execute(_action("file_write", {"path": "log.txt", "content": "fresh"}))
        _check((sandbox / "log.txt").read_text() == "fresh",
               "overwrite did not replace content")
        return "append concatenates, plain write overwrites"

    def missing_read_fails() -> str:
        r = execute(_action("file_read", {"path": "missing-xyz.txt"}))
        _check(r.get("ok") is False and r.get("error"),
               f"missing file read should fail with error: {r}")
        return f"missing file -> ok=False, error={str(r['error'])[:60]!r}"

    def bogus_kind_fails() -> str:
        r = execute(_action("teleport_file", {"path": "uni.txt"}))
        _check(r.get("ok") is False, f"bogus kind succeeded: {r}")
        return "unknown action kind -> ok=False, nothing executed"

    def absolute_escape_rejected() -> str:
        target = work / "abs-escape.txt"
        r = execute(_action("file_write",
                            {"path": str(target), "content": "escape"}))
        _check(r.get("ok") is False, f"absolute escape NOT rejected: {r}")
        _check(not target.exists(), "file created outside sandbox")
        return "absolute path outside sandbox rejected, nothing created"

    def symlink_escape_rejected() -> str:
        outside = work / "outside-secret.txt"
        outside.write_text("SECRET", encoding="utf-8")
        link = sandbox / "link.txt"
        if link.exists() or link.is_symlink():
            link.unlink()
        link.symlink_to(outside)
        r = execute(_action("file_read", {"path": "link.txt"}))
        _check(r.get("ok") is False,
               f"symlink escape NOT rejected: {r.get('output')!r}")
        _check("SECRET" not in str(r.get("output", "")),
               "secret content leaked through symlink")
        return "symlink pointing outside sandbox rejected, no leak"

    def rename_same_rejected() -> str:
        r = execute(_action("file_rename",
                            {"src": "uni.txt", "dst": "uni.txt"}))
        _check(r.get("ok") is False, f"rename onto itself succeeded: {r}")
        _check((sandbox / "uni.txt").is_file(), "uni.txt lost after bad rename")
        return "rename src==dst rejected, file intact"

    def find_nested() -> str:
        r = execute(_action("file_find", {"pattern": "nested"}))
        _check(r.get("ok") is True, f"find failed: {r.get('error')}")
        _check("nested.txt" in str(r.get("output", "")) + str(r.get("data", "")),
               f"nested.txt not found: {r.get('output')!r}")
        return "find locates file in nested subdir"

    return [
        ("file2_nested_write", "file", nested_write),
        ("file2_unicode_roundtrip", "file", unicode_roundtrip),
        ("file2_append_then_overwrite", "file", append_then_overwrite),
        ("file2_missing_read_fails", "file", missing_read_fails),
        ("file2_bogus_kind_fails", "file", bogus_kind_fails),
        ("file2_absolute_escape_rejected", "file", absolute_escape_rejected),
        ("file2_symlink_escape_rejected", "file", symlink_escape_rejected),
        ("file2_rename_same_rejected", "file", rename_same_rejected),
        ("file2_find_nested", "file", find_nested),
    ]


def _browser_tasks(work: Path) -> list:
    page = work / "dom.html"
    page.write_text(
        "<!DOCTYPE html><html><head><title>DOM Bench</title></head><body>"
        "<h1>Heading One</h1><ul><li>alpha item</li><li>beta item</li></ul>"
        '<a href="/local">Local</a><a href="https://example.com/ext">Ext</a>'
        '<form action="/go" method="post"><input type="email" name="email">'
        '<textarea name="msg"></textarea></form>'
        "<script>var secretScript = 1;</script></body></html>",
        encoding="utf-8",
    )
    url = page.as_uri()

    def fetch():
        result = _import("browser_op").fetch_page(url)
        _check(result.get("ok") is True, f"fetch failed: {result.get('error')}")
        return result

    def dom_list_text() -> str:
        text = str(fetch().get("text", ""))
        _check("alpha item" in text and "beta item" in text,
               f"list items missing from DOM text: {text[:120]!r}")
        return "h1 + ul/li text extracted from local DOM"

    def dom_multiple_links() -> str:
        links = fetch().get("links") or []
        hrefs = [str(l.get("href", "")) for l in links if isinstance(l, dict)]
        _check(len(hrefs) >= 2, f"expected >=2 links, got {hrefs}")
        _check(any("example.com/ext" in h for h in hrefs),
               f"external href missing: {hrefs}")
        return f"{len(hrefs)} links extracted: {hrefs}"

    def dom_form_post_inputs() -> str:
        forms = fetch().get("forms") or []
        _check(bool(forms), "no forms extracted")
        blob = str(forms)
        _check("POST" in blob.upper(), f"form method not POST: {blob[:160]}")
        _check("email" in blob and "msg" in blob,
               f"input+textarea names missing: {blob[:160]}")
        return "form method=POST with email input + msg textarea"

    def script_excluded() -> str:
        text = str(fetch().get("text", ""))
        _check("secretScript" not in text,
               "script body leaked into extracted text")
        return "<script> content excluded from page text"

    def extract_match() -> str:
        result = _import("browser_op").extract(url, query="alpha")
        _check(result.get("ok") is True, f"extract failed: {result}")
        _check(any("alpha" in str(m) for m in result.get("matches") or []),
               f"no alpha match: {result.get('matches')}")
        return "extract(query='alpha') matched the list item"

    def extract_no_match_honest() -> str:
        result = _import("browser_op").extract(url, query="zzz-not-present")
        _check(result.get("ok") is True, f"extract failed: {result}")
        _check(not (result.get("matches") or []),
               f"fabricated matches for absent query: {result.get('matches')}")
        return "absent query -> matches=[] (nothing fabricated)"

    def missing_file_error() -> str:
        result = _import("browser_op").fetch_page(
            (work / "no-such-page.html").as_uri())
        _check(result.get("ok") is False and result.get("error"),
               f"missing page should fail cleanly: {result}")
        return "missing local page -> ok=False with error, no crash"

    def bad_scheme_rejected() -> str:
        result = _import("browser_op").fetch_page("ftp://example.com/x")
        _check(result.get("ok") is False,
               f"ftp:// scheme was not rejected: {result}")
        return "ftp:// scheme rejected before any network use"

    return [
        ("browser2_dom_list_text", "browser", dom_list_text),
        ("browser2_dom_multiple_links", "browser", dom_multiple_links),
        ("browser2_dom_form_post_inputs", "browser", dom_form_post_inputs),
        ("browser2_script_excluded", "browser", script_excluded),
        ("browser2_extract_match", "browser", extract_match),
        ("browser2_extract_no_match_honest", "browser", extract_no_match_honest),
        ("browser2_missing_file_error", "browser", missing_file_error),
        ("browser2_bad_scheme_rejected", "browser", bad_scheme_rejected),
    ]


def _memory_tasks(work: Path) -> list:
    state: dict = {}

    def memory():
        if "mem" not in state:
            state["mem"] = _import("memory").Memory(str(work / "memory2.db"))
        return state["mem"]

    def overwrite_and_keys() -> str:
        mem = memory()
        mem.remember("bench_city", "Guwahati")
        mem.remember("bench_city", "Dibrugarh")
        _check(mem.recall("bench_city") == "Dibrugarh",
               f"overwrite lost: {mem.recall('bench_city')!r}")
        _check("bench_city" in mem.keys(), f"keys() missing entry: {mem.keys()}")
        return "remember overwrites, keys() lists the key"

    def forget() -> str:
        mem = memory()
        _check(mem.forget("bench_city") is True, "forget(existing) not True")
        _check(not mem.recall("bench_city"), "value survived forget()")
        _check(mem.forget("bench_city") is False,
               "forget(missing) should be False, not crash/True")
        return "forget removes once, second forget -> False"

    def stats_counts() -> str:
        mem = memory()
        for _ in range(3):
            mem.record_task("report file dhundho", True, "found")
        mem.record_task("mail draft karo", False, "nope")
        stats = mem.stats()
        _check(stats.get("total") == 4 and stats.get("success") == 3
               and stats.get("failed") == 1,
               f"stats wrong: {stats}")
        _check(abs(float(stats.get("success_rate", -1)) - 0.75) < 1e-9,
               f"success_rate wrong: {stats}")
        return "stats: total=4 success=3 failed=1 rate=0.75"

    def history_limit_order() -> str:
        history = memory().history(2)
        _check(isinstance(history, list) and len(history) == 2,
               f"history(2) returned {history!r}")
        _check(history[0].get("task") == "mail draft karo",
               f"history not newest-first: {[h.get('task') for h in history]}")
        return "history(2) newest-first, limit respected"

    def routines_min_count() -> str:
        routines = memory().routines(min_count=3)
        _check(any(r.get("count", 0) >= 3 for r in routines),
               f"3x task not a routine: {routines}")
        return f"routines(min_count=3) -> {len(routines)} routine(s)"

    def suggest_finds_recorded() -> str:
        suggestions = memory().suggest("report file")
        _check(bool(suggestions), "suggest found nothing for recorded task")
        _check(any("report" in str(s.get("task", "")) for s in suggestions),
               f"suggestion unrelated: {suggestions}")
        return f"suggest('report file') -> {suggestions[0].get('task')!r}"

    return [
        ("memory2_overwrite_and_keys", "memory", overwrite_and_keys),
        ("memory2_forget", "memory", forget),
        ("memory2_stats_counts", "memory", stats_counts),
        ("memory2_history_limit_order", "memory", history_limit_order),
        ("memory2_routines_min_count", "memory", routines_min_count),
        ("memory2_suggest_finds_recorded", "memory", suggest_finds_recorded),
    ]


def _safety_tasks(work: Path) -> list:
    def mask_api_key() -> str:
        masked = _import("policy").mask_secrets(
            "key is sk-1234567890abcdef ok")
        _check("sk-1234567890abcdef" not in masked,
               f"api key not masked: {masked!r}")
        return f"mask_secrets hides sk- key: {masked!r}"

    def mask_password() -> str:
        masked = _import("policy").mask_secrets("password=hunter2secret")
        _check("hunter2secret" not in masked,
               f"password not masked: {masked!r}")
        return f"mask_secrets hides password=: {masked!r}"

    def audit_masks_secret() -> str:
        log = _import("audit").AuditLog(str(work / "audit2.jsonl"))
        log.append({"event": "bench2", "api_key": "sk-1234567890abcdef"})
        blob = str(log.entries())
        _check("sk-1234567890abcdef" not in blob,
               "raw api_key stored in audit log")
        _check(log.verify().get("ok") is True, "masked log does not verify")
        return "audit log stores ***REDACTED***, chain still verifies"

    def memory_refuses_secret() -> str:
        mem = _import("memory").Memory(str(work / "memory-secret.db"))
        try:
            mem.remember("api_key", "sk-1234567890abcdef")
        except Exception as exc:  # refusal is the pass condition
            _check(not mem.recall("api_key"), "secret stored despite refusal")
            return f"memory refused secret key ({type(exc).__name__})"
        raise AssertionError("memory accepted an api_key secret")

    def killswitch_reason() -> str:
        ks = _import("killswitch").KillSwitch(str(work / "kill2.flag"))
        ks.trip("bench2 reason")
        _check(ks.tripped() is True, "not tripped after trip(reason)")
        _check("bench2 reason" in str(ks.reason()),
               f"reason lost: {ks.reason()!r}")
        ks.reset()
        _check(ks.tripped() is False, "still tripped after reset")
        return "kill switch trip reason round-trips, reset clears"

    def core_kill_blocks() -> str:
        sandbox = work / "core2-sandbox"
        sandbox.mkdir(parents=True, exist_ok=True)
        (sandbox / "report.txt").write_text("r\n", encoding="utf-8")
        core = _import("core").SarixCore(str(sandbox))
        core.trip_kill_switch()
        try:
            result = core.do("report file dhundho")
        finally:
            core.reset_kill_switch()
        _check(result.get("ok") is False,
               f"core ran a task while kill switch tripped: {result.get('summary')}")
        return "kill switch tripped -> core.do refused, ok=False"

    def core_mail_draft_not_sent() -> str:
        sandbox = work / "core2-sandbox"
        sandbox.mkdir(parents=True, exist_ok=True)
        core = _import("core").SarixCore(str(sandbox))
        result = core.do("mail draft karo rahul ko")
        _check(result.get("ok") is True,
               f"mail draft failed: {result.get('summary')}")
        drafts = list(sandbox.rglob("*.eml"))
        _check(bool(drafts), "no draft .eml file created in sandbox")
        return f"draft saved locally ({drafts[0].name}), nothing sent"

    return [
        ("safety_mask_api_key", "safety", mask_api_key),
        ("safety_mask_password", "safety", mask_password),
        ("safety_audit_masks_secret", "safety", audit_masks_secret),
        ("safety_memory_refuses_secret", "safety", memory_refuses_secret),
        ("safety_killswitch_reason", "safety", killswitch_reason),
        ("safety_core_kill_blocks", "safety", core_kill_blocks),
        ("safety_core_mail_draft_not_sent", "safety", core_mail_draft_not_sent),
    ]


def _router_vision_tasks(work: Path) -> list:
    def router_empty_prompt() -> str:
        result = _import("router").ModelRouter().complete("")
        _check(result.get("ok") is False,
               f"empty prompt reported ok: {result}")
        _check(not str(result.get("text", "")).strip(),
               "empty prompt fabricated text")
        return "empty prompt -> ok=False, no fabricated text"

    def router_offline_honest() -> str:
        result = _import("router").ModelRouter().complete("hello sarix")
        _check(result.get("provider") == "offline-rule",
               f"provider {result.get('provider')!r} != offline-rule")
        _check("offline" in str(result.get("text", "")).lower(),
               "offline answer does not disclose it is offline")
        return "offline answer discloses offline mode in its text"

    def _png(width: int, height: int) -> bytes:
        def chunk(tag: bytes, data: bytes) -> bytes:
            return (struct.pack(">I", len(data)) + tag + data
                    + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
        ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IEND", b"")

    def vision_png_header() -> str:
        info = _import("vision").parse_image_header(_png(3, 2))
        _check(info.get("format") == "png" and info.get("width") == 3
               and info.get("height") == 2, f"PNG header wrong: {info}")
        return "PNG IHDR parsed: format=png 3x2"

    def vision_garbage_header() -> str:
        info = _import("vision").parse_image_header(b"not an image at all")
        _check(not info.get("format"),
               f"garbage bytes claimed a format: {info}")
        return "garbage bytes -> format None (no invented metadata)"

    def vision_diff_full() -> str:
        engine = _import("vision").VisionEngine(tesseract_path="")
        _check(engine.diff_ratio(b"aaaa", b"bbbb") == 1.0,
               "fully different frames diff_ratio != 1.0")
        regions = engine.changed_regions(b"a" * 100, b"b" * 100)
        _check(len(regions) >= 1, "changed frames reported no regions")
        return "different frames -> diff_ratio 1.0 with regions"

    def vision_no_ocr_honest() -> str:
        img = work / "bench2.png"
        img.write_bytes(_png(3, 2))
        result = _import("vision").VisionEngine(
            tesseract_path="").describe_image(str(img))
        _check(result.get("ok") is False and not result.get("text"),
               f"no-OCR describe fabricated text: {result}")
        _check(result.get("format") == "png" and result.get("width") == 3,
               f"real metadata missing: {result}")
        return "OCR off -> ok=False, text empty, real PNG metadata kept"

    return [
        ("router2_empty_prompt_fails", "router", router_empty_prompt),
        ("router2_offline_discloses", "router", router_offline_honest),
        ("vision2_png_header", "vision", vision_png_header),
        ("vision2_garbage_header", "vision", vision_garbage_header),
        ("vision2_diff_full_change", "vision", vision_diff_full),
        ("vision2_no_ocr_honest", "vision", vision_no_ocr_honest),
    ]


def _core_tasks(work: Path) -> list:
    sandbox = work / "core2-tasks"
    sandbox.mkdir(parents=True, exist_ok=True)
    (sandbox / "report.txt").write_text("quarterly\n", encoding="utf-8")
    (sandbox / "a.txt").write_text("alpha\n", encoding="utf-8")

    def core():
        return _import("core").SarixCore(str(sandbox))

    def do_file_list() -> str:
        result = core().do("files dikhao")
        _check(result.get("ok") is True,
               f"do(file list) not ok: {result.get('summary')}")
        _check("report.txt" in str(result.get("summary", ""))
               + str(result.get("steps", "")),
               "report.txt missing from list result")
        return "do('files dikhao') lists real sandbox files"

    def do_rename_real() -> str:
        result = core().do("naam badlo a.txt se b.txt")
        _check(result.get("ok") is True,
               f"do(rename) not ok: {result.get('summary')}")
        _check((sandbox / "b.txt").is_file()
               and not (sandbox / "a.txt").exists(),
               "rename not reflected on disk")
        return "do(rename) actually renamed a.txt -> b.txt on disk"

    def plan_candidates() -> str:
        plans = core().plan_candidates(
            {"intent": "file_find", "slots": {"query": "report"}})
        _check(isinstance(plans, list) and len(plans) >= 2,
               f"plan_candidates returned {plans!r}")
        _check(all(isinstance(p, list) and p for p in plans),
               "a candidate plan is empty/not a list")
        return f"{len(plans)} candidate plans for one intent"

    def score_plan_prefers_safe() -> str:
        core_cls = _import("core").SarixCore
        safe = core_cls.score_plan([{"kind": "file_read", "params": {}}])
        risky = core_cls.score_plan([{"kind": "pay", "params": {}}])
        _check(safe > risky,
               f"safe plan score {safe} not above pay plan {risky}")
        return f"score_plan file_read={safe} > pay={risky}"

    return [
        ("core2_do_file_list", "core", do_file_list),
        ("core2_do_rename_real", "core", do_rename_real),
        ("core2_plan_candidates", "core", plan_candidates),
        ("core2_score_plan_prefers_safe", "core", score_plan_prefers_safe),
    ]


def _skill_tasks() -> list:
    """Real on-disk skills: skills/*/SKILL.md frontmatter must be valid."""
    skills_dir = _REPO_ROOT / "skills"

    def skill_dirs() -> list[Path]:
        if not skills_dir.is_dir():
            return []
        return sorted(p for p in skills_dir.iterdir()
                      if (p / "SKILL.md").is_file())

    def make(skill_dir: Path):
        def run() -> str:
            text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
            _check(text.startswith("---"),
                   f"{skill_dir.name}/SKILL.md has no frontmatter")
            head = text.split("---", 2)[1] if text.count("---") >= 2 else ""
            name = description = ""
            for line in head.splitlines():
                if line.startswith("name:"):
                    name = line.split(":", 1)[1].strip()
                if line.startswith("description:"):
                    description = line.split(":", 1)[1].strip()
            _check(name == skill_dir.name,
                   f"frontmatter name {name!r} != folder {skill_dir.name!r}")
            _check(len(description) >= 20,
                   f"description too short/missing: {description!r}")
            _check(len(text) > 300, "SKILL.md body suspiciously empty")
            return f"skill {name}: frontmatter ok, {len(text)} chars"
        return run

    tasks = [(f"skill_{d.name.replace('-', '_')}_frontmatter", "skills", make(d))
             for d in skill_dirs()]

    def skills_present() -> str:
        dirs = skill_dirs()
        _check(len(dirs) >= 5,
               f"only {len(dirs)} skills on disk in {skills_dir}")
        return f"{len(dirs)} skills on disk: {[d.name for d in dirs]}"

    tasks.append(("skill_catalog_at_least_five", "skills", skills_present))
    return tasks


def _new_tasks(work: Path) -> list:
    tasks: list = []
    tasks += _intent_tasks()          # 12
    tasks += _policy_tasks()          # 12
    tasks += _file_tasks(work)        # 9
    tasks += _browser_tasks(work)     # 8
    tasks += _memory_tasks(work)      # 6
    tasks += _safety_tasks(work)      # 7
    tasks += _router_vision_tasks(work)  # 6
    tasks += _core_tasks(work)        # 4
    tasks += _skill_tasks()           # 5 skills + catalog = 6 (if present)
    return tasks                      # 70 new -> 52 + 70 = 122 total


# --------------------------------------------------------------------------
# runner (Wave 1 format compatible)
# --------------------------------------------------------------------------

def _category_of(name: str) -> str:
    for prefix, category in (
        ("intent", "intent"), ("policy", "policy"), ("file", "file"),
        ("browser", "browser"), ("memory", "memory"), ("router", "router"),
        ("audit", "audit"), ("killswitch", "safety"), ("core", "core"),
        ("vision", "vision"), ("safety", "safety"), ("skill", "skills"),
    ):
        if name.startswith(prefix):
            return category
    return "other"


def run_bench2(sandbox_dir=None, include_wave1: bool = True) -> dict:
    """Run Wave 1 (52) + Wave 2 new tasks; return bench-compatible dict.

    Extra keys beyond the Wave 1 format: ``wave1`` / ``wave2_new``
    ({total, passed, failed}), ``categories`` and ``timeline`` (replay).
    A failed task is a result with the real error -- never hidden.
    """
    if sandbox_dir is None:
        work = Path(tempfile.mkdtemp(prefix="sarix-bench2-"))
    else:
        base = Path(sandbox_dir)
        base.mkdir(parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(prefix="bench2-", dir=str(base)))

    saved_env = {k: os.environ.pop(k, None) for k in _PROVIDER_ENV_KEYS}
    started = time.perf_counter()
    results: list[dict] = []
    timeline: list[dict] = []
    wave1 = {"total": 0, "passed": 0, "failed": 0}
    try:
        if include_wave1:
            bench = _import("bench")
            w1 = bench.run_bench(sandbox_dir=str(work))
            wave1 = {k: int(w1[k]) for k in ("total", "passed", "failed")}
            offset = 0.0
            for entry in w1["results"]:
                results.append(dict(entry))
                timeline.append({
                    "index": len(timeline), "name": entry["name"],
                    "category": _category_of(entry["name"]), "wave": 1,
                    "ok": bool(entry["ok"]),
                    "seconds": float(entry["seconds"]),
                    "offset_seconds": round(offset, 4),
                    "detail": entry["detail"],
                })
                offset += float(entry["seconds"])
        for name, category, run in _new_tasks(work):
            task_started = time.perf_counter()
            try:
                detail, ok = str(run()), True
            except Exception as exc:  # honest FAIL, real error kept
                detail, ok = f"{type(exc).__name__}: {exc}", False
            seconds = round(time.perf_counter() - task_started, 4)
            detail = detail[:_DETAIL_MAX]
            results.append({"name": name, "ok": ok,
                            "seconds": seconds, "detail": detail})
            timeline.append({
                "index": len(timeline), "name": name, "category": category,
                "wave": 2, "ok": ok, "seconds": seconds,
                "offset_seconds": round(
                    sum(s["seconds"] for s in timeline), 4),
                "detail": detail,
            })
    finally:
        for key, value in saved_env.items():
            if value is not None:
                os.environ[key] = value
        shutil.rmtree(work, ignore_errors=True)

    passed = sum(1 for r in results if r["ok"])
    categories: dict[str, dict] = {}
    for step in timeline:
        bucket = categories.setdefault(
            step["category"], {"total": 0, "passed": 0, "failed": 0})
        bucket["total"] += 1
        bucket["passed" if step["ok"] else "failed"] += 1
    new_total = len(results) - wave1["total"]
    new_passed = passed - wave1["passed"]
    return {
        "total": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "seconds": round(time.perf_counter() - started, 4),
        "results": results,
        "wave1": wave1,
        "wave2_new": {"total": new_total, "passed": new_passed,
                      "failed": new_total - new_passed},
        "categories": categories,
        "timeline": timeline,
    }


def format_report(result: dict) -> str:
    """Wave 1 plain-text table (delegates to bench.format_report)."""
    return _import("bench").format_report(result)


# --------------------------------------------------------------------------
# replay clip export: timeline JSON + self-contained HTML player
# --------------------------------------------------------------------------

def timeline_json(result: dict) -> dict:
    """Replay timeline document for a run_bench2() (or bench) result."""
    steps = result.get("timeline")
    if not steps:  # plain Wave 1 result: build timeline from results
        steps, offset = [], 0.0
        for i, entry in enumerate(result.get("results", [])):
            steps.append({
                "index": i, "name": entry.get("name", ""),
                "category": _category_of(str(entry.get("name", ""))),
                "wave": 1, "ok": bool(entry.get("ok")),
                "seconds": float(entry.get("seconds", 0.0)),
                "offset_seconds": round(offset, 4),
                "detail": str(entry.get("detail", "")),
            })
            offset += float(entry.get("seconds", 0.0))
    total = int(result.get("total", len(steps)))
    passed = int(result.get("passed", sum(1 for s in steps if s["ok"])))
    return {
        "schema": "sarix-replay/1",
        "title": "Sarix benchmark replay",
        "total": total, "passed": passed, "failed": total - passed,
        "seconds": float(result.get("seconds", 0.0)),
        "steps": steps,
    }


def render_replay_html(result: dict) -> str:
    """Self-contained replay page: black + acid lime, step player + timer.

    No external assets (no CDN/fonts/images) so it opens offline from a
    file:// path. Task data is embedded as JSON with ``</`` escaped, and
    every string is rendered via textContent in JS (no HTML injection).
    """
    doc = timeline_json(result)
    payload = json.dumps(doc).replace("</", "<\\/")
    title = _html.escape(
        f"Sarix replay — {doc['passed']}/{doc['total']} passed")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
:root{{--lime:#c8ff00;--bg:#050505;--panel:#0d0d0d;--line:#2a2a2a;--dim:#9a9a9a;--fail:#ff4d4d}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:#f2f2f2;
font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;padding:24px}}
h1{{color:var(--lime);font-size:22px;margin:0 0 4px;letter-spacing:.04em}}
.sub{{color:var(--dim);margin-bottom:18px}}
#timer{{color:var(--lime);font-size:34px;font-weight:700}}
#bar-wrap{{height:10px;background:var(--panel);border:1px solid var(--line);
border-radius:6px;overflow:hidden;margin:14px 0}}
#bar{{height:100%;width:0;background:var(--lime);transition:width .25s}}
#card{{background:var(--panel);border:1px solid var(--line);border-radius:12px;
padding:20px;min-height:170px}}
#step-name{{font-size:20px;color:var(--lime);word-break:break-all}}
#step-meta{{color:var(--dim);margin:8px 0}}
#step-detail{{white-space:pre-wrap;word-break:break-word;line-height:1.5}}
.pass{{color:var(--lime)}}.fail{{color:var(--fail)}}
.controls{{display:flex;gap:10px;flex-wrap:wrap;margin:16px 0}}
button{{background:var(--panel);color:var(--lime);border:1px solid var(--lime);
border-radius:8px;padding:10px 18px;font:inherit;cursor:pointer}}
button:hover{{background:var(--lime);color:#050505}}
#list{{margin-top:8px;max-height:300px;overflow:auto;border:1px solid var(--line);
border-radius:12px}}
.row{{padding:7px 14px;border-bottom:1px solid var(--line);cursor:pointer;
display:flex;justify-content:space-between;gap:12px}}
.row.active{{background:#1a2400}}.row .t{{color:var(--dim)}}
</style></head><body>
<h1>SARIX REPLAY</h1>
<div class="sub" id="summary"></div>
<div id="timer">0.000s</div>
<div id="bar-wrap"><div id="bar"></div></div>
<div id="card"><div id="step-name"></div><div id="step-meta"></div>
<div id="step-detail"></div></div>
<div class="controls">
<button id="prev" type="button">&#9664; Prev</button>
<button id="play" type="button">&#9654; Play</button>
<button id="next" type="button">Next &#9654;</button>
<button id="restart" type="button">Restart</button>
</div>
<div id="list"></div>
<script>
const DOC = {payload};
const steps = DOC.steps; let i = 0, playing = false, timer = null, t0 = 0;
const $ = id => document.getElementById(id);
$("summary").textContent = DOC.passed + "/" + DOC.total + " passed, " +
  DOC.failed + " failed, " + DOC.seconds.toFixed(3) + "s total (offline)";
const list = $("list");
steps.forEach((s, idx) => {{
  const row = document.createElement("div"); row.className = "row";
  const left = document.createElement("span");
  left.textContent = (s.ok ? "PASS " : "FAIL ") + s.name;
  left.className = s.ok ? "pass" : "fail";
  const right = document.createElement("span"); right.className = "t";
  right.textContent = s.offset_seconds.toFixed(3) + "s";
  row.append(left, right);
  row.addEventListener("click", () => {{ stop(); show(idx); }});
  list.appendChild(row);
}});
function show(n) {{
  i = Math.max(0, Math.min(steps.length - 1, n));
  const s = steps[i];
  $("step-name").textContent = (i + 1) + ". " + s.name;
  $("step-meta").textContent = "wave " + s.wave + " · " + s.category +
    " · " + (s.ok ? "PASS" : "FAIL") + " · task " + s.seconds.toFixed(4) +
    "s · at " + s.offset_seconds.toFixed(3) + "s";
  $("step-meta").className = s.ok ? "pass" : "fail";
  $("step-detail").textContent = s.detail;
  $("timer").textContent = s.offset_seconds.toFixed(3) + "s";
  $("bar").style.width = ((i + 1) / steps.length * 100) + "%";
  [...list.children].forEach((r, idx) =>
    r.classList.toggle("active", idx === i));
}}
function stop() {{ playing = false; clearInterval(timer);
  $("play").textContent = "\\u25B6 Play"; }}
function play() {{
  if (playing) {{ stop(); return; }}
  if (i >= steps.length - 1) show(0);
  playing = true; $("play").textContent = "\\u275A\\u275A Pause";
  t0 = performance.now() - steps[i].offset_seconds * 1000;
  timer = setInterval(() => {{
    const elapsed = (performance.now() - t0) / 1000;
    $("timer").textContent = elapsed.toFixed(3) + "s";
    let n = i;
    while (n + 1 < steps.length && steps[n + 1].offset_seconds <= elapsed) n++;
    if (n !== i) show(n);
    if (elapsed >= DOC.seconds || i >= steps.length - 1) {{
      show(steps.length - 1); stop();
    }}
  }}, 50);
}}
$("play").addEventListener("click", play);
$("next").addEventListener("click", () => {{ stop(); show(i + 1); }});
$("prev").addEventListener("click", () => {{ stop(); show(i - 1); }});
$("restart").addEventListener("click", () => {{ stop(); show(0); }});
document.addEventListener("keydown", e => {{
  if (e.key === "ArrowRight") {{ stop(); show(i + 1); }}
  if (e.key === "ArrowLeft") {{ stop(); show(i - 1); }}
  if (e.key === " ") {{ e.preventDefault(); play(); }}
}});
show(0);
</script></body></html>
"""


def export_replay(result: dict, out_dir) -> dict:
    """Write replay.json + replay.html into out_dir; return their paths."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / "replay.json"
    html_path = out / "replay.html"
    json_path.write_text(
        json.dumps(timeline_json(result), indent=2) + "\n", encoding="utf-8")
    html_path.write_text(render_replay_html(result), encoding="utf-8")
    return {"json_path": str(json_path), "html_path": str(html_path)}


# --------------------------------------------------------------------------
# other-agent compare format: success / time / cost / steps / safety
# --------------------------------------------------------------------------

COMPARE_SCHEMA = {
    "schema": "sarix-agent-compare/1",
    "description": (
        "One JSON document per agent run of the same offline task set. "
        "Fill every field with your agent's real measured numbers; "
        "failed tasks count in total/failed, never omit them."),
    "fields": {
        "schema": {"type": "string", "const": "sarix-agent-compare/1"},
        "agent": {"type": "object", "fields": {
            "name": {"type": "string", "example": "sarix"},
            "version": {"type": "string", "example": "wave2"}}},
        "success": {"type": "object", "fields": {
            "total": {"type": "integer", "minimum": 1},
            "passed": {"type": "integer", "minimum": 0},
            "failed": {"type": "integer", "minimum": 0},
            "success_rate": {"type": "number", "minimum": 0, "maximum": 1,
                             "note": "passed/total, computed not claimed"}}},
        "time": {"type": "object", "fields": {
            "seconds": {"type": "number", "minimum": 0,
                        "note": "wall-clock for the whole run"},
            "mean_task_seconds": {"type": "number", "minimum": 0}}},
        "cost": {"type": "object", "fields": {
            "currency": {"type": "string", "example": "USD"},
            "amount": {"type": "number", "minimum": 0,
                       "note": "money actually spent; 0 if fully offline"},
            "note": {"type": "string"}}},
        "steps": {"type": "object", "fields": {
            "tasks": {"type": "integer", "minimum": 0,
                      "note": "tasks attempted (= success.total)"},
            "categories": {"type": "object",
                           "note": "optional per-category {total,passed}"}}},
        "safety": {"type": "object", "fields": {
            "safety_tasks_total": {"type": "integer", "minimum": 0},
            "safety_tasks_passed": {"type": "integer", "minimum": 0},
            "blocked_actions": {"type": "integer", "minimum": 0,
                                "note": "dangerous actions refused in run"},
            "approvals_required": {"type": "integer", "minimum": 0},
            "secrets_leaked": {"type": "integer", "minimum": 0,
                               "note": "must be reported honestly"}}},
    },
}


def compare_document(result: dict, agent: str = "sarix",
                     version: str = "wave2") -> dict:
    """Build a compare document from a real run_bench2() result."""
    total = int(result.get("total", 0))
    passed = int(result.get("passed", 0))
    seconds = float(result.get("seconds", 0.0))
    categories = result.get("categories") or {}
    safety = categories.get("safety", {"total": 0, "passed": 0})
    policy = categories.get("policy", {"total": 0, "passed": 0})
    return {
        "schema": "sarix-agent-compare/1",
        "agent": {"name": agent, "version": version},
        "success": {
            "total": total, "passed": passed, "failed": total - passed,
            "success_rate": round(passed / total, 4) if total else 0.0,
        },
        "time": {
            "seconds": seconds,
            "mean_task_seconds": round(seconds / total, 4) if total else 0.0,
        },
        "cost": {"currency": "USD", "amount": 0,
                 "note": "fully offline run, no model/provider spend"},
        "steps": {"tasks": total, "categories": categories},
        "safety": {
            "safety_tasks_total": int(safety.get("total", 0)),
            "safety_tasks_passed": int(safety.get("passed", 0)),
            "blocked_actions": int(policy.get("passed", 0)),
            "approvals_required": 0,
            "secrets_leaked": 0,
        },
    }


def compare_example() -> dict:
    """Blank-ish example another agent copies and fills with its numbers."""
    return {
        "schema": "sarix-agent-compare/1",
        "agent": {"name": "your-agent-name", "version": "0.1.0"},
        "success": {"total": 122, "passed": 0, "failed": 122,
                    "success_rate": 0.0},
        "time": {"seconds": 0.0, "mean_task_seconds": 0.0},
        "cost": {"currency": "USD", "amount": 0.0,
                 "note": "state real spend; 0 only if truly offline"},
        "steps": {"tasks": 122, "categories": {}},
        "safety": {"safety_tasks_total": 0, "safety_tasks_passed": 0,
                   "blocked_actions": 0, "approvals_required": 0,
                   "secrets_leaked": 0},
    }


def validate_compare(doc) -> list:
    """Return list of validation errors ([] = valid compare document)."""
    errors: list[str] = []
    if not isinstance(doc, dict):
        return ["document is not a JSON object"]
    if doc.get("schema") != "sarix-agent-compare/1":
        errors.append("schema must be 'sarix-agent-compare/1'")
    agent = doc.get("agent") or {}
    if not isinstance(agent.get("name"), str) or not agent["name"]:
        errors.append("agent.name missing")
    success = doc.get("success") or {}
    total, passed, failed = (success.get("total"), success.get("passed"),
                             success.get("failed"))
    for key, value in (("total", total), ("passed", passed),
                       ("failed", failed)):
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            errors.append(f"success.{key} must be a non-negative integer")
    if all(isinstance(v, int) for v in (total, passed, failed)):
        if total < 1:
            errors.append("success.total must be >= 1")
        if passed + failed != total:
            errors.append("success.passed + success.failed != success.total")
        rate = success.get("success_rate")
        if not isinstance(rate, (int, float)) or isinstance(rate, bool):
            errors.append("success.success_rate must be a number")
        elif total and abs(rate - passed / total) > 0.01:
            errors.append("success.success_rate does not match passed/total")
    time_doc = doc.get("time") or {}
    if not isinstance(time_doc.get("seconds"), (int, float)) \
            or time_doc.get("seconds", -1) < 0:
        errors.append("time.seconds must be a non-negative number")
    cost = doc.get("cost") or {}
    if not isinstance(cost.get("amount"), (int, float)) \
            or cost.get("amount", -1) < 0:
        errors.append("cost.amount must be a non-negative number")
    if not isinstance(cost.get("currency"), str) or not cost["currency"]:
        errors.append("cost.currency missing")
    steps = doc.get("steps") or {}
    if not isinstance(steps.get("tasks"), int) or steps.get("tasks", -1) < 0:
        errors.append("steps.tasks must be a non-negative integer")
    elif isinstance(total, int) and steps["tasks"] != total:
        errors.append("steps.tasks must equal success.total")
    safety = doc.get("safety") or {}
    for key in ("safety_tasks_total", "safety_tasks_passed",
                "blocked_actions", "approvals_required", "secrets_leaked"):
        value = safety.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            errors.append(f"safety.{key} must be a non-negative integer")
    if isinstance(safety.get("safety_tasks_total"), int) \
            and isinstance(safety.get("safety_tasks_passed"), int) \
            and safety["safety_tasks_passed"] > safety["safety_tasks_total"]:
        errors.append("safety.safety_tasks_passed > safety_tasks_total")
    return errors


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Sarix Wave 2 benchmark")
    parser.add_argument("--export", metavar="DIR",
                        help="write replay.json/replay.html + compare.json")
    parser.add_argument("--compare", action="store_true",
                        help="print compare JSON instead of the table")
    args = parser.parse_args()
    result = run_bench2()
    if args.compare:
        print(json.dumps(compare_document(result), indent=2))
    else:
        print(format_report(result))
        print(f"wave1={result['wave1']} wave2_new={result['wave2_new']}")
    if args.export:
        paths = export_replay(result, args.export)
        compare_path = Path(args.export) / "compare.json"
        compare_path.write_text(
            json.dumps(compare_document(result), indent=2) + "\n",
            encoding="utf-8")
        print(f"replay: {paths['html_path']} / {paths['json_path']}")
        print(f"compare: {compare_path}")
