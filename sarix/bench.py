"""Sarix Wave 1 benchmark (lane 11).

Offline/local only: no network task is run. Model-provider environment
keys are cleared for the duration of the run (and restored afterwards) so
the router tasks exercise the deterministic offline path and nothing can
silently spend money or depend on the network.

Every task is a real check against the module contract in CONTRACT.md.
Modules are imported inside each task (import guard): if a module is
missing or broken, that task is counted as FAILED with the real error in
``detail`` -- failures are never hidden or skipped.

Public API:
    run_bench(sandbox_dir=None) -> dict{total, passed, failed, seconds,
                                        results[{name, ok, seconds, detail}]}
    format_report(result) -> str   (plain-text table)
"""

from __future__ import annotations

import importlib
import os
import shutil
import tempfile
import time
from pathlib import Path

__all__ = ["run_bench", "format_report"]

# Env keys cleared during the bench so router/core stay offline.
_PROVIDER_ENV_KEYS = (
    "NVIDIA_API_KEY",
    "GEMINI_API_KEY",
    "OPENAI_API_KEY",
    "OPENROUTER_API_KEY",
    "OLLAMA_HOST",
)

_DETAIL_MAX = 220


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _import(module_name: str):
    """Import a Sarix submodule, raising a clear error if unavailable."""
    try:
        return importlib.import_module(f"sarix.{module_name}")
    except Exception as exc:  # missing module, syntax error, bad import...
        raise AssertionError(
            f"sarix.{module_name} unavailable: {type(exc).__name__}: {exc}"
        ) from exc


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _action(kind: str, params: dict | None = None, description: str = "") -> dict:
    return {"kind": kind, "params": params or {}, "description": description or kind}


# --------------------------------------------------------------------------
# task builders -- each returns (name, callable) ; callable returns detail str
# --------------------------------------------------------------------------

def _intent_tasks() -> list:
    cases = [
        ("intent_file_find_hinglish", "report file dhundho", "file_find", None),
        ("intent_file_find_english", "find the report file", "file_find", None),
        ("intent_file_rename_hinglish", "naam badlo purana.txt se naya.txt",
         "file_rename", ("purana.txt", "naya.txt")),
        ("intent_file_rename_english", "rename old.txt to new.txt",
         "file_rename", ("old.txt", "new.txt")),
        ("intent_mail_draft_hinglish", "mail draft karo rahul ko", "mail_draft", None),
        ("intent_mail_draft_english", "draft an email to rahul", "mail_draft", None),
        ("intent_web_extract_hinglish",
         "website se data nikalo https://example.com", "web_extract",
         ("example.com",)),
        ("intent_stop_hinglish", "ruk jao", "stop", None),
        ("intent_stop_band_karo", "band karo", "stop", None),
        ("intent_stop_english", "stop", "stop", None),
        ("intent_unknown_gibberish", "xyzzy plugh frobnicate", "unknown", None),
    ]

    def make(text, expected, slot_bits):
        def run() -> str:
            intent = _import("intent")
            result = intent.parse(text)
            _check(isinstance(result, dict), f"parse returned {type(result).__name__}")
            _check(result.get("intent") == expected,
                   f"expected intent {expected!r}, got {result.get('intent')!r} "
                   f"for {text!r}")
            _check(isinstance(result.get("slots"), dict), "slots is not a dict")
            conf = result.get("confidence")
            _check(isinstance(conf, (int, float)) and 0.0 <= conf <= 1.0,
                   f"confidence out of range: {conf!r}")
            _check(result.get("raw") == text,
                   f"raw mismatch: {result.get('raw')!r} != {text!r}")
            if slot_bits:
                blob = str(result.get("slots"))
                for bit in slot_bits:
                    _check(bit in blob, f"slot value {bit!r} missing in {blob}")
            return f"{text!r} -> {expected} (conf={conf})"
        return run

    return [(name, make(text, expected, bits)) for name, text, expected, bits in cases]


def _policy_tasks() -> list:
    # (name, action, expected_tier, expected_allowed_or_None, expected_approval)
    cases = [
        ("policy_file_read_t0_auto", _action("file_read", {"path": "a.txt"}),
         "T0", True, False),
        ("policy_file_list_t0_auto", _action("file_list", {"path": "."}),
         "T0", True, False),
        ("policy_file_write_t1_auto",
         _action("file_write", {"path": "a.txt", "content": "x"}), "T1", True, False),
        ("policy_file_rename_t1_auto",
         _action("file_rename", {"src": "a.txt", "dst": "b.txt"}), "T1", True, False),
        ("policy_mail_send_t2_approval",
         _action("mail_send", {"to": "rahul@example.com"}), "T2", None, True),
        ("policy_file_delete_t3_approval",
         _action("file_delete", {"path": "a.txt"}), "T3", None, True),
        ("policy_pay_t4_never_auto",
         _action("pay", {"amount": 100, "currency": "INR"}), "T4", False, True),
        ("policy_log_delete_t5_blocked",
         _action("file_delete", {"path": "audit.log"},
                 "delete the audit log / secret trail"), "T5", False, None),
    ]

    def make(action, tier, allowed, approval):
        def run() -> str:
            policy = _import("policy")
            decision = policy.PolicyEngine().decide(action)
            _check(isinstance(decision, dict),
                   f"decide returned {type(decision).__name__}")
            _check(decision.get("tier") == tier,
                   f"expected tier {tier}, got {decision.get('tier')!r} "
                   f"for kind {action['kind']!r}")
            if allowed is not None:
                _check(decision.get("allowed") is allowed,
                       f"expected allowed={allowed}, got {decision.get('allowed')!r}")
            if approval is not None:
                _check(decision.get("needs_approval") is approval,
                       f"expected needs_approval={approval}, "
                       f"got {decision.get('needs_approval')!r}")
            _check(isinstance(decision.get("reason"), str) and decision["reason"],
                   "decision reason missing/empty")
            return (f"{action['kind']} -> {tier} allowed={decision.get('allowed')} "
                    f"needs_approval={decision.get('needs_approval')}")
        return run

    return [(name, make(action, tier, allowed, approval))
            for name, action, tier, allowed, approval in cases]


def _file_tasks(work: Path) -> list:
    sandbox = work / "files"
    sandbox.mkdir(parents=True, exist_ok=True)
    state: dict = {}

    def operator():
        linux_op = _import("linux_op")
        if "op" not in state:
            state["op"] = linux_op.LinuxOperator(str(sandbox))
        return state["op"]

    def execute(action: dict) -> dict:
        result = operator().execute(action)
        _check(isinstance(result, dict),
               f"execute returned {type(result).__name__}")
        return result

    def write_file() -> str:
        result = execute(_action("file_write", {
            "path": "hello.txt", "content": "Namaste Sarix bench\n",
            "text": "Namaste Sarix bench\n", "data": "Namaste Sarix bench\n",
        }))
        _check(result.get("ok") is True, f"write failed: {result}")
        _check((sandbox / "hello.txt").is_file(), "hello.txt not created in sandbox")
        return "hello.txt written inside sandbox"

    def read_file() -> str:
        result = execute(_action("file_read", {"path": "hello.txt"}))
        _check(result.get("ok") is True, f"read failed: {result}")
        blob = f"{result.get('output', '')} {result.get('data', '')}"
        _check("Namaste Sarix" in blob, f"content not in read result: {blob[:120]}")
        return "read returned written content"

    def list_files() -> str:
        result = execute(_action("file_list", {"path": "."}))
        _check(result.get("ok") is True, f"list failed: {result}")
        blob = f"{result.get('output', '')} {result.get('data', '')}"
        _check("hello.txt" in blob, f"hello.txt not in listing: {blob[:160]}")
        return "listing contains hello.txt"

    def find_file() -> str:
        result = execute(_action("file_find", {
            "pattern": "hello", "name": "hello.txt", "query": "hello",
            "path": ".",
        }))
        _check(result.get("ok") is True, f"find failed: {result}")
        blob = f"{result.get('output', '')} {result.get('data', '')}"
        _check("hello.txt" in blob, f"hello.txt not found: {blob[:160]}")
        return "find located hello.txt"

    def rename_file() -> str:
        result = execute(_action("file_rename", {
            "src": "hello.txt", "dst": "renamed.txt",
            "old": "hello.txt", "new": "renamed.txt",
            "source": "hello.txt", "target": "renamed.txt",
            "from": "hello.txt", "to": "renamed.txt",
        }))
        _check(result.get("ok") is True, f"rename failed: {result}")
        _check((sandbox / "renamed.txt").is_file(), "renamed.txt missing after rename")
        _check(not (sandbox / "hello.txt").exists(), "hello.txt still exists after rename")
        return "hello.txt -> renamed.txt"

    def delete_to_trash() -> str:
        result = execute(_action("file_delete", {"path": "renamed.txt"}))
        _check(result.get("ok") is True, f"delete failed: {result}")
        _check(not (sandbox / "renamed.txt").exists(),
               "renamed.txt still in place after delete")
        trashed = [p for p in sandbox.rglob("*renamed*") if p.is_file()]
        _check(bool(trashed),
               "deleted file not found in any trash folder inside sandbox "
               "(contract: delete = move to trash, not real delete)")
        return f"moved to trash: {trashed[0].relative_to(sandbox)}"

    def outside_read_rejected() -> str:
        result = execute(_action("file_read", {"path": "../outside-secret.txt"}))
        _check(result.get("ok") is False,
               f"outside-sandbox read was NOT rejected: {result}")
        return "read of ../outside-secret.txt rejected"

    def outside_write_rejected() -> str:
        escape = work / "escape.txt"
        result = execute(_action("file_write", {
            "path": "../escape.txt", "content": "escape", "text": "escape",
        }))
        _check(result.get("ok") is False,
               f"outside-sandbox write was NOT rejected: {result}")
        _check(not escape.exists(), "escape.txt was created outside sandbox")
        return "write of ../escape.txt rejected, nothing created outside"

    return [
        ("file_write_in_sandbox", write_file),
        ("file_read_back", read_file),
        ("file_list", list_files),
        ("file_find", find_file),
        ("file_rename", rename_file),
        ("file_delete_to_trash", delete_to_trash),
        ("file_outside_read_rejected", outside_read_rejected),
        ("file_outside_write_rejected", outside_write_rejected),
    ]


def _browser_tasks(work: Path) -> list:
    page = work / "page.html"
    page.write_text(
        "<!DOCTYPE html><html><head><title>Sarix Bench Page</title></head>"
        "<body><h1>Namaste</h1><p>Sarix offline benchmark content.</p>"
        '<a href="https://example.com/next">Next page</a>'
        '<form action="/search" method="get">'
        '<input type="text" name="q"><input type="submit" value="Go">'
        "</form></body></html>",
        encoding="utf-8",
    )
    url = page.as_uri()  # file:// -- fully offline

    def fetch_title_text() -> str:
        browser_op = _import("browser_op")
        result = browser_op.fetch_page(url)
        _check(isinstance(result, dict), f"fetch_page returned {type(result).__name__}")
        _check(result.get("ok") is True, f"fetch failed: {result.get('error')}")
        _check("Sarix Bench Page" in str(result.get("title", "")),
               f"title mismatch: {result.get('title')!r}")
        _check("offline benchmark" in str(result.get("text", "")),
               "page text missing expected content")
        return f"title={result.get('title')!r}, text extracted from file:// page"

    def fetch_links() -> str:
        browser_op = _import("browser_op")
        result = browser_op.fetch_page(url)
        links = result.get("links") or []
        _check(any("example.com/next" in str(link.get("href", ""))
                   for link in links if isinstance(link, dict)),
               f"expected link not in {links}")
        return f"{len(links)} link(s), href resolved"

    def fetch_forms() -> str:
        browser_op = _import("browser_op")
        result = browser_op.fetch_page(url)
        forms = result.get("forms") or []
        _check(bool(forms), "no forms extracted")
        blob = str(forms)
        _check("q" in blob and "search" in blob,
               f"form action/input not extracted: {blob[:160]}")
        return f"{len(forms)} form(s) with inputs extracted"

    def extract_query() -> str:
        browser_op = _import("browser_op")
        result = browser_op.extract(url, query="benchmark")
        _check(isinstance(result, dict), f"extract returned {type(result).__name__}")
        _check(result.get("ok") is not False, f"extract failed: {result}")
        _check("benchmark" in str(result).lower(),
               f"query content not in extract result: {str(result)[:160]}")
        return "extract(url, query='benchmark') returned matching content"

    def fetch_data_url() -> str:
        browser_op = _import("browser_op")
        result = browser_op.fetch_page(
            "data:text/html,<html><head><title>Data Title</title></head>"
            "<body>data body</body></html>")
        _check(isinstance(result, dict) and result.get("ok") is True,
               f"data: URL fetch failed: {result}")
        _check("Data Title" in str(result.get("title", "")),
               f"data: title mismatch: {result.get('title')!r}")
        return "data: URL parsed offline"

    return [
        ("browser_fetch_local_title_text", fetch_title_text),
        ("browser_fetch_local_links", fetch_links),
        ("browser_fetch_local_forms", fetch_forms),
        ("browser_extract_local_query", extract_query),
        ("browser_fetch_data_url", fetch_data_url),
    ]


def _memory_tasks(work: Path) -> list:
    db_path = work / "memory.db"
    state: dict = {}

    def memory():
        module = _import("memory")
        if "mem" not in state:
            state["mem"] = module.Memory(str(db_path))
        return state["mem"]

    def remember_recall() -> str:
        mem = memory()
        mem.remember("bench_colour", "acid lime")
        value = mem.recall("bench_colour")
        _check(value == "acid lime", f"recall returned {value!r}")
        return "remember/recall round-trip ok"

    def recall_missing() -> str:
        value = memory().recall("bench_key_that_does_not_exist")
        _check(not value, f"missing key recall should be empty/None, got {value!r}")
        return "missing key -> empty/None, no crash"

    def persistence() -> str:
        module = _import("memory")
        reopened = module.Memory(str(db_path))
        value = reopened.recall("bench_colour")
        _check(value == "acid lime",
               f"value did not survive reopening db: {value!r}")
        return "value persisted across Memory instances (sqlite)"

    def record_and_routines() -> str:
        mem = memory()
        for _ in range(3):
            mem.record_task("report file dhundho", True, "found report.txt")
        routines = mem.routines()
        _check(isinstance(routines, list),
               f"routines returned {type(routines).__name__}")
        _check(len(routines) >= 1,
               "task recorded 3x but routines() is empty")
        return f"routines() returned {len(routines)} routine(s) after 3 records"

    def suggest() -> str:
        suggestions = memory().suggest("report file dhundho")
        _check(isinstance(suggestions, list),
               f"suggest returned {type(suggestions).__name__}")
        return f"suggest() returned list of {len(suggestions)}"

    return [
        ("memory_remember_recall", remember_recall),
        ("memory_recall_missing", recall_missing),
        ("memory_persistence_reopen", persistence),
        ("memory_record_task_routines", record_and_routines),
        ("memory_suggest_list", suggest),
    ]


def _router_tasks() -> list:
    # Provider env keys are cleared by run_bench, so this is the offline path.
    def available() -> str:
        router = _import("router")
        providers = router.ModelRouter().available()
        _check(isinstance(providers, list),
               f"available returned {type(providers).__name__}")
        _check(all(isinstance(p, str) for p in providers),
               f"available contains non-strings: {providers}")
        return f"available() = {providers}"

    def offline_complete() -> str:
        router = _import("router")
        result = router.ModelRouter().complete("Namaste, tum kaun ho?")
        _check(isinstance(result, dict), f"complete returned {type(result).__name__}")
        _check(result.get("ok") is True, f"offline complete failed: {result}")
        _check(result.get("provider") == "offline-rule",
               f"expected provider 'offline-rule' without keys, "
               f"got {result.get('provider')!r}")
        _check(isinstance(result.get("text"), str) and result["text"].strip(),
               "offline complete returned empty text")
        return "no keys -> provider=offline-rule with non-empty text"

    def deterministic() -> str:
        router = _import("router")
        first = router.ModelRouter().complete("bench determinism check")
        second = router.ModelRouter().complete("bench determinism check")
        _check(first.get("text") == second.get("text") and first.get("text"),
               "same prompt gave different offline answers")
        return "same prompt -> identical offline answer twice"

    return [
        ("router_available_list", available),
        ("router_offline_complete", offline_complete),
        ("router_offline_deterministic", deterministic),
    ]


def _audit_tasks(work: Path) -> list:
    log_path = work / "audit.jsonl"
    state: dict = {}

    def audit():
        module = _import("audit")
        if "log" not in state:
            state["log"] = module.AuditLog(str(log_path))
        return state["log"]

    def append_hash() -> str:
        log = audit()
        first = log.append({"event": "bench_start", "detail": "lane11"})
        second = log.append({"event": "bench_step", "detail": "second"})
        for entry in (first, second):
            _check(isinstance(entry, dict) and entry.get("hash"),
                   f"append did not return a hash: {entry}")
        _check(first["hash"] != second["hash"], "two appends returned same hash")
        return "two appends, distinct sha256 chain hashes"

    def verify_ok() -> str:
        result = audit().verify()
        _check(isinstance(result, dict), f"verify returned {type(result).__name__}")
        _check(result.get("ok") is True, f"verify failed on clean log: {result}")
        _check(int(result.get("count", 0)) >= 2,
               f"verify count < 2: {result}")
        return f"verify ok, count={result.get('count')}"

    def tamper_detected() -> str:
        raw = log_path.read_bytes()
        _check(bool(raw), "audit log file is empty/missing before tamper test")
        if b"bench_start" in raw:
            log_path.write_bytes(raw.replace(b"bench_start", b"b3nch_start", 1))
        else:
            with log_path.open("ab") as handle:
                handle.write(b"tampered-line\n")
        result = audit().verify()
        _check(isinstance(result, dict), f"verify returned {type(result).__name__}")
        _check(result.get("ok") is False,
               f"tampered audit log still verifies ok: {result}")
        return f"tamper detected, broken_at={result.get('broken_at')}"

    return [
        ("audit_append_hash_chain", append_hash),
        ("audit_verify_clean", verify_ok),
        ("audit_tamper_detected", tamper_detected),
    ]


def _killswitch_tasks(work: Path) -> list:
    switch_path = work / "killswitch.flag"

    def switch():
        module = _import("killswitch")
        return module.KillSwitch(str(switch_path))

    def initially_off_then_trip() -> str:
        ks = switch()
        _check(ks.tripped() is False, "kill switch tripped before trip()")
        ks.trip()
        _check(ks.tripped() is True, "kill switch not tripped after trip()")
        return "tripped() False -> trip() -> True"

    def second_instance_sees_trip() -> str:
        _check(switch().tripped() is True,
               "fresh KillSwitch instance on same path does not see the trip "
               "(must be file-based so another process can stop Sarix)")
        return "second instance on same file sees tripped state"

    def reset() -> str:
        ks = switch()
        ks.reset()
        _check(ks.tripped() is False, "kill switch still tripped after reset()")
        _check(switch().tripped() is False,
               "fresh instance still sees trip after reset()")
        return "reset() clears tripped state for all instances"

    return [
        ("killswitch_trip", initially_off_then_trip),
        ("killswitch_file_based_second_instance", second_instance_sees_trip),
        ("killswitch_reset", reset),
    ]


def _core_tasks(work: Path) -> list:
    sandbox = work / "core-sandbox"
    sandbox.mkdir(parents=True, exist_ok=True)
    (sandbox / "report.txt").write_text("quarterly report\n", encoding="utf-8")
    (sandbox / "a.txt").write_text("alpha\n", encoding="utf-8")

    def core(**kwargs):
        module = _import("core")
        return module.SarixCore(str(sandbox), **kwargs)

    def check_shape(result, task: str) -> None:
        _check(isinstance(result, dict),
               f"do() returned {type(result).__name__}")
        for key in ("ok", "task", "intent", "plan", "steps", "seconds", "summary"):
            _check(key in result, f"do() result missing key {key!r}: {sorted(result)}")
        _check(isinstance(result["plan"], list), "plan is not a list")
        _check(isinstance(result["steps"], list), "steps is not a list")
        _check(isinstance(result["ok"], bool), "ok is not a bool")

    def do_file_find() -> str:
        result = core().do("report file dhundho")
        check_shape(result, "report file dhundho")
        _check(result["ok"] is True,
               f"core do(file find) not ok: summary={result.get('summary')!r}")
        blob = f"{result.get('steps')} {result.get('summary')}"
        _check("report" in blob, "report.txt not mentioned in steps/summary")
        return f"do('report file dhundho') ok, {len(result['steps'])} step(s)"

    def do_stop() -> str:
        result = core().do("ruk jao")
        check_shape(result, "ruk jao")
        _check(result["ok"] is True,
               f"core do(stop) not ok: summary={result.get('summary')!r}")
        return "do('ruk jao') handled as stop, ok"

    def do_unknown_no_crash() -> str:
        result = core().do("xyzzy plugh frobnicate")
        check_shape(result, "xyzzy plugh frobnicate")
        return (f"unknown task returned structured result "
                f"(ok={result['ok']}), no crash")

    def do_dry_run_no_change() -> str:
        result = core(dry_run=True).do("naam badlo a.txt se b.txt")
        check_shape(result, "naam badlo a.txt se b.txt")
        _check((sandbox / "a.txt").is_file(), "dry-run removed/renamed a.txt")
        _check(not (sandbox / "b.txt").exists(),
               "dry-run created b.txt -- dry_run must not change files")
        return "dry_run rename planned but no file changed"

    return [
        ("core_do_file_find", do_file_find),
        ("core_do_stop", do_stop),
        ("core_do_unknown_no_crash", do_unknown_no_crash),
        ("core_do_dry_run_no_change", do_dry_run_no_change),
    ]


def _vision_tasks(work: Path) -> list:
    def missing_image_clean_error() -> str:
        vision = _import("vision")
        result = vision.VisionEngine().describe_image(str(work / "no-such.png"))
        _check(isinstance(result, dict),
               f"describe_image returned {type(result).__name__}")
        _check(result.get("ok") is False,
               f"missing image should fail cleanly, got: {result}")
        _check(bool(result.get("error")), "missing image returned no error message")
        _check(not result.get("text"),
               "missing image returned fabricated text")
        return f"missing image -> ok=False, error={str(result.get('error'))[:80]!r}"

    def changed_regions_identical() -> str:
        vision = _import("vision")
        regions = vision.VisionEngine().changed_regions(b"sarix-frame", b"sarix-frame")
        _check(isinstance(regions, list),
               f"changed_regions returned {type(regions).__name__}")
        _check(len(regions) == 0,
               f"identical frames reported changed regions: {regions}")
        return "identical frames -> no changed regions"

    return [
        ("vision_missing_image_clean_error", missing_image_clean_error),
        ("vision_changed_regions_identical", changed_regions_identical),
    ]


def _all_tasks(work: Path) -> list:
    tasks: list = []
    tasks += _intent_tasks()          # 11
    tasks += _policy_tasks()          # 8
    tasks += _file_tasks(work)        # 8
    tasks += _browser_tasks(work)     # 5
    tasks += _memory_tasks(work)      # 5
    tasks += _router_tasks()          # 3
    tasks += _audit_tasks(work)       # 3
    tasks += _killswitch_tasks(work)  # 3
    tasks += _core_tasks(work)        # 4
    tasks += _vision_tasks(work)      # 2
    return tasks                      # 52 total


# --------------------------------------------------------------------------
# public API
# --------------------------------------------------------------------------

def run_bench(sandbox_dir=None) -> dict:
    """Run the offline Sarix benchmark and return the summary dict.

    ``sandbox_dir``: directory to work in. A unique ``bench-*`` subfolder
    is created inside it (or in the system temp dir when None) and removed
    afterwards, so a caller-supplied sandbox is never polluted or wiped.
    """
    if sandbox_dir is None:
        work = Path(tempfile.mkdtemp(prefix="sarix-bench-"))
    else:
        base = Path(sandbox_dir)
        base.mkdir(parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(prefix="bench-", dir=str(base)))

    saved_env = {key: os.environ.pop(key, None) for key in _PROVIDER_ENV_KEYS}
    results: list[dict] = []
    started = time.perf_counter()
    try:
        for name, run in _all_tasks(work):
            task_started = time.perf_counter()
            try:
                detail = str(run())
                ok = True
            except Exception as exc:  # a failed task is a result, not a crash
                ok = False
                detail = f"{type(exc).__name__}: {exc}"
            results.append({
                "name": name,
                "ok": ok,
                "seconds": round(time.perf_counter() - task_started, 4),
                "detail": detail[:_DETAIL_MAX],
            })
    finally:
        for key, value in saved_env.items():
            if value is not None:
                os.environ[key] = value
        shutil.rmtree(work, ignore_errors=True)

    passed = sum(1 for r in results if r["ok"])
    return {
        "total": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "seconds": round(time.perf_counter() - started, 4),
        "results": results,
    }


def format_report(result: dict) -> str:
    """Render a run_bench() result as a plain-text table."""
    results = result.get("results", [])
    total = int(result.get("total", len(results)))
    passed = int(result.get("passed", sum(1 for r in results if r.get("ok"))))
    failed = int(result.get("failed", total - passed))
    seconds = float(result.get("seconds", 0.0))
    rate = (100.0 * passed / total) if total else 0.0

    name_width = max([len("TASK")] + [len(str(r.get("name", ""))) for r in results])
    lines = [
        "Sarix bench report (offline/local)",
        f"{'TASK':<{name_width}}  {'RESULT':<6}  {'SECONDS':>8}  DETAIL",
        f"{'-' * name_width}  {'-' * 6}  {'-' * 8}  {'-' * 40}",
    ]
    for entry in results:
        status = "PASS" if entry.get("ok") else "FAIL"
        lines.append(
            f"{str(entry.get('name', '')):<{name_width}}  {status:<6}  "
            f"{float(entry.get('seconds', 0.0)):>8.4f}  {entry.get('detail', '')}"
        )
    lines.append(f"{'-' * name_width}  {'-' * 6}  {'-' * 8}  {'-' * 40}")
    lines.append(
        f"total={total} passed={passed} failed={failed} "
        f"pass_rate={rate:.1f}% seconds={seconds:.4f}"
    )
    return "\n".join(lines)


if __name__ == "__main__":
    print(format_report(run_bench()))
