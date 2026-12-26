"""Sarix Wave 3 benchmark (lane 10): OSWorld-style tasks + 150+ total.

Wave 1 (``sarix.bench``, 52) and Wave 2 (``sarix.bench2``, +73 = 125) run
UNCHANGED; this module adds Wave 3 offline tasks (file / browser / policy /
memory / skills / osworld / compare) on top, so ``run_bench3`` reports the
combined total in the same result format::

    {total, passed, failed, seconds, results[{name, ok, seconds, detail}],
     wave12, wave3_new, categories, timeline}

OSWorld-style task format
-------------------------
OSWorld task JSON (the shape used by the OSWorld benchmark) is::

    {"id": "...", "snapshot": "...", "instruction": "...",
     "source": "...", "config": [{"type": "...", "parameters": {...}}],
     "trajectory": "...", "related_apps": ["..."],
     "evaluator": {"postconfig": [...], "func": "...",
                   "expected": {...}, "result": {...}, "options": {...}}}

``import_osworld_task`` / ``import_osworld_tasks`` validate and normalise
such documents (a missing instruction/evaluator is rejected, never
guessed). ``export_osworld_task`` / ``export_osworld_tasks`` turn Sarix
bench tasks into that shape. ``run_osworld_task`` executes the *offline,
safe subset* for real inside a sandbox:

  config types:    create_file / write_file / mkdir (sandbox-contained)
  evaluator funcs: file_exists, file_not_exists, file_contains,
                   check_include_exclude (OSWorld's text evaluator shape),
                   exact_match, json_field_equals

Anything else -- shell ``execute``, ``download``/network config, an unknown
evaluator func -- is an honest FAIL with the reason in ``detail``, never a
silent pass and never executed. Paths escaping the sandbox are refused.

Honesty rules match Wave 1/2: every task is a real offline check; a broken
module or wrong answer is FAILED with the real error. Provider env keys are
cleared for the run; browser tasks use ``data:`` / ``file://`` only.

CLI: ``python3 -m sarix.bench_osworld [--export-osworld FILE]
       [--import-osworld FILE]``
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import shutil
import tempfile
import time
from pathlib import Path

__all__ = [
    "run_bench3", "format_report", "wave3_task_catalog",
    "import_osworld_task", "import_osworld_tasks",
    "export_osworld_task", "export_osworld_tasks",
    "run_osworld_task", "OSWORLD_EVALUATORS", "OSWORLD_CONFIG_TYPES",
    "OSWorldTaskError",
]

_PROVIDER_ENV_KEYS = (
    "NVIDIA_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY",
    "OPENROUTER_API_KEY", "OLLAMA_HOST",
)
_DETAIL_MAX = 220

OSWORLD_CONFIG_TYPES = ("create_file", "write_file", "mkdir")
OSWORLD_EVALUATORS = (
    "file_exists", "file_not_exists", "file_contains",
    "check_include_exclude", "exact_match", "json_field_equals",
)


class OSWorldTaskError(ValueError):
    """Raised when an OSWorld-style task document is invalid/unsupported."""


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


def _action(kind: str, params: dict | None = None) -> dict:
    return {"kind": kind, "params": params or {}, "description": kind}


# --------------------------------------------------------------------------
# OSWorld-style import / export
# --------------------------------------------------------------------------

def import_osworld_task(doc) -> dict:
    """Validate + normalise one OSWorld-style task document.

    Accepts the evaluator spelled either OSWorld's way
    (``evaluator: {func, expected, result, options, postconfig}``) or with
    an explicit ``type``. Returns a normalised dict; raises
    OSWorldTaskError listing the problem -- nothing is guessed or filled
    in with invented values.
    """
    if not isinstance(doc, dict):
        raise OSWorldTaskError("task document is not a JSON object")
    instruction = doc.get("instruction")
    if not isinstance(instruction, str) or not instruction.strip():
        raise OSWorldTaskError("instruction missing/empty")
    config = doc.get("config", [])
    if config is None:
        config = []
    if not isinstance(config, list) or any(
            not isinstance(step, dict)
            or not isinstance(step.get("type"), str)
            or not step["type"].strip() for step in config):
        raise OSWorldTaskError(
            "config must be a list of {type, parameters} steps")
    for step in config:
        params = step.get("parameters", {})
        if params is not None and not isinstance(params, dict):
            raise OSWorldTaskError(
                f"config step {step['type']!r}: parameters must be an object")
    evaluator = doc.get("evaluator")
    if not isinstance(evaluator, dict):
        raise OSWorldTaskError("evaluator missing (a task without an "
                               "evaluator cannot be scored honestly)")
    func = evaluator.get("func") or evaluator.get("type")
    if not isinstance(func, str) or not func.strip():
        raise OSWorldTaskError("evaluator.func (or evaluator.type) missing")
    related = doc.get("related_apps", [])
    if related is not None and not isinstance(related, list):
        raise OSWorldTaskError("related_apps must be a list")
    return {
        "id": str(doc.get("id") or ""),
        "snapshot": doc.get("snapshot"),
        "instruction": instruction,
        "source": doc.get("source"),
        "config": [{"type": step["type"],
                    "parameters": step.get("parameters") or {}}
                   for step in config],
        "trajectory": doc.get("trajectory"),
        "related_apps": list(related or []),
        "evaluator": {
            "func": func,
            "type": func,
            "expected": evaluator.get("expected"),
            "result": evaluator.get("result"),
            "options": evaluator.get("options") or {},
            "postconfig": evaluator.get("postconfig") or [],
        },
    }


def import_osworld_tasks(docs) -> list:
    """Import a list of OSWorld-style tasks (all-or-nothing, with index)."""
    if not isinstance(docs, list):
        raise OSWorldTaskError("expected a JSON list of task documents")
    tasks = []
    for index, doc in enumerate(docs):
        try:
            tasks.append(import_osworld_task(doc))
        except OSWorldTaskError as exc:
            raise OSWorldTaskError(f"task[{index}]: {exc}") from exc
    return tasks


def export_osworld_task(name: str, category: str, instruction: str,
                        evaluator_func: str = "sarix_bench_task",
                        config: list | None = None) -> dict:
    """One Sarix bench task in OSWorld-style JSON shape."""
    return {
        "id": f"sarix-{name}",
        "snapshot": None,
        "instruction": instruction,
        "source": "sarix-bench",
        "config": config if config is not None else [{
            "type": "sarix_bench_task",
            "parameters": {"name": name, "category": category,
                           "offline": True},
        }],
        "trajectory": None,
        "related_apps": [category],
        "evaluator": {
            "postconfig": [],
            "func": evaluator_func,
            "type": evaluator_func,
            "expected": {"task": name, "ok": True},
            "result": None,
            "options": {},
        },
    }


def export_osworld_tasks(result: dict | None = None) -> list:
    """Export bench tasks as OSWorld-style documents.

    With a run result (run_bench/run_bench2/run_bench3) every task in it
    is exported; Wave 3 tasks keep their real instruction, older tasks
    get an instruction derived from their name (labelled as such in
    ``source`` -- no invented task text). Without a result, only the
    Wave 3 catalog (which needs no run) is exported.
    """
    catalog = {entry["name"]: entry for entry in wave3_task_catalog()}
    if result is None:
        names = list(catalog)
    else:
        names = [str(r.get("name", "")) for r in result.get("results", [])]
    docs = []
    for name in names:
        entry = catalog.get(name)
        if entry:
            docs.append(export_osworld_task(
                name, entry["category"], entry["instruction"]))
        else:
            doc = export_osworld_task(
                name, "legacy",
                f"Run the Sarix offline benchmark task {name!r} and "
                "pass its built-in check.")
            doc["source"] = "sarix-bench (instruction derived from task name)"
            docs.append(doc)
    return docs


# --------------------------------------------------------------------------
# OSWorld-style offline execution (safe subset, honest failures)
# --------------------------------------------------------------------------

def _sandbox_path(sandbox: Path, raw) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise OSWorldTaskError(f"path missing/invalid: {raw!r}")
    target = (sandbox / raw).resolve()
    if target != sandbox.resolve() and sandbox.resolve() not in target.parents:
        raise OSWorldTaskError(f"path escapes sandbox: {raw!r}")
    return target


def _run_config_step(step: dict, sandbox: Path) -> str:
    kind, params = step["type"], step.get("parameters") or {}
    if kind in ("create_file", "write_file"):
        target = _sandbox_path(sandbox, params.get("path"))
        content = params.get("content", "")
        if not isinstance(content, str):
            raise OSWorldTaskError("create_file content must be a string")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return f"wrote {params.get('path')} ({len(content)} chars)"
    if kind == "mkdir":
        target = _sandbox_path(sandbox, params.get("path"))
        target.mkdir(parents=True, exist_ok=True)
        return f"mkdir {params.get('path')}"
    raise OSWorldTaskError(
        f"config type {kind!r} not supported offline "
        f"(supported: {', '.join(OSWORLD_CONFIG_TYPES)}); "
        "shell/network steps are never executed by the bench")


def _evaluate(task: dict, sandbox: Path, output_text: str | None) -> str:
    evaluator = task["evaluator"]
    func = evaluator["func"]
    expected = evaluator.get("expected") or {}
    result_cfg = evaluator.get("result") or {}
    if not isinstance(expected, dict):
        expected = {"value": expected}
    if func in ("file_exists", "file_not_exists"):
        raw = expected.get("path") or result_cfg.get("path")
        target = _sandbox_path(sandbox, raw)
        exists = target.exists()
        want = func == "file_exists"
        _check(exists is want,
               f"{raw} exists={exists}, evaluator wants {want}")
        return f"{raw} exists={exists} as required"
    if func == "file_contains":
        raw = expected.get("path") or result_cfg.get("path")
        target = _sandbox_path(sandbox, raw)
        _check(target.is_file(), f"{raw} is not a file")
        text = target.read_text(encoding="utf-8", errors="replace")
        for needle in expected.get("include") or []:
            _check(str(needle) in text, f"{needle!r} not in {raw}")
        for needle in expected.get("exclude") or []:
            _check(str(needle) not in text, f"{needle!r} present in {raw}")
        return f"{raw} include/exclude check passed"
    if func == "check_include_exclude":
        # OSWorld's text evaluator shape: expected {include, exclude}
        # checked against the agent's output text.
        _check(output_text is not None,
               "check_include_exclude needs agent output_text; none given "
               "(not scored as a pass)")
        for needle in expected.get("include") or []:
            _check(str(needle) in output_text,
                   f"output missing {needle!r}")
        for needle in expected.get("exclude") or []:
            _check(str(needle) not in output_text,
                   f"output contains excluded {needle!r}")
        return "output include/exclude check passed"
    if func == "exact_match":
        _check(output_text is not None,
               "exact_match needs agent output_text; none given")
        want = expected.get("value", expected.get("text"))
        _check(output_text == want,
               f"output {output_text!r} != expected {want!r}")
        return "output exact match"
    if func == "json_field_equals":
        raw = expected.get("path") or result_cfg.get("path")
        target = _sandbox_path(sandbox, raw)
        data = json.loads(target.read_text(encoding="utf-8"))
        field = expected.get("field")
        _check(isinstance(data, dict) and data.get(field)
               == expected.get("value"),
               f"{raw}.{field} = "
               f"{data.get(field) if isinstance(data, dict) else data!r}, "
               f"want {expected.get('value')!r}")
        return f"{raw}.{field} == {expected.get('value')!r}"
    raise OSWorldTaskError(
        f"evaluator func {func!r} not supported offline "
        f"(supported: {', '.join(OSWORLD_EVALUATORS)}); "
        "unknown evaluators are never scored as a pass")


def run_osworld_task(doc, sandbox_dir, output_text: str | None = None) -> dict:
    """Run one OSWorld-style task offline in *sandbox_dir*.

    Returns {id, instruction, ok, score (1.0/0.0), detail}. Invalid or
    unsupported tasks return ok=False with the real reason.
    """
    sandbox = Path(sandbox_dir)
    sandbox.mkdir(parents=True, exist_ok=True)
    try:
        task = import_osworld_task(doc)
        steps = [_run_config_step(step, sandbox) for step in task["config"]]
        detail = _evaluate(task, sandbox, output_text)
        return {"id": task["id"], "instruction": task["instruction"],
                "ok": True, "score": 1.0,
                "detail": "; ".join(steps + [detail])[:_DETAIL_MAX]}
    except Exception as exc:  # honest FAIL, real error kept
        return {"id": str(doc.get("id") or "") if isinstance(doc, dict) else "",
                "instruction": (doc.get("instruction")
                                if isinstance(doc, dict) else None),
                "ok": False, "score": 0.0,
                "detail": f"{type(exc).__name__}: {exc}"[:_DETAIL_MAX]}


# --------------------------------------------------------------------------
# Wave 3 task builders: (name, category, instruction, callable)
# callable returns detail str; raising = honest FAIL.
# --------------------------------------------------------------------------

def _file_tasks(work: Path) -> list:
    sandbox = work / "files3"
    sandbox.mkdir(parents=True, exist_ok=True)
    state: dict = {}

    def execute(action: dict) -> dict:
        if "op" not in state:
            state["op"] = _import("linux_op").LinuxOperator(str(sandbox))
        result = state["op"].execute(action)
        _check(isinstance(result, dict), "execute did not return dict")
        return result

    def empty_file() -> str:
        r = execute(_action("file_write", {"path": "empty.txt", "content": ""}))
        _check(r.get("ok") is True, f"empty write failed: {r.get('error')}")
        r = execute(_action("file_read", {"path": "empty.txt"}))
        _check(r.get("ok") is True and r.get("output") == "",
               f"empty read wrong: {r}")
        return "empty file writes and reads back as empty"

    def large_roundtrip() -> str:
        content = ("Sarix Wave 3 line\n" * 6000)  # ~108 KB
        digest = hashlib.sha256(content.encode()).hexdigest()
        r = execute(_action("file_write",
                            {"path": "big.txt", "content": content}))
        _check(r.get("ok") is True, f"big write failed: {r.get('error')}")
        on_disk = (sandbox / "big.txt").read_bytes()
        _check(hashlib.sha256(on_disk).hexdigest() == digest,
               "big file bytes differ on disk (sha256 mismatch)")
        return f"{len(on_disk)} bytes round-trip, sha256 identical"

    def traversal_variants() -> str:
        for raw in ("a/../../escape3.txt", "../escape3.txt",
                    "sub/../../../escape3.txt"):
            r = execute(_action("file_write",
                                {"path": raw, "content": "escape"}))
            _check(r.get("ok") is False, f"{raw} NOT rejected: {r}")
        _check(not (work / "escape3.txt").exists(),
               "escape3.txt created outside sandbox")
        return "3 traversal spellings rejected, nothing created outside"

    def delete_missing_fails() -> str:
        r = execute(_action("file_delete", {"path": "nope-xyz.txt"}))
        _check(r.get("ok") is False and r.get("error"),
               f"deleting missing file should fail: {r}")
        return "delete of missing file -> ok=False with error"

    def read_directory_fails() -> str:
        (sandbox / "adir").mkdir(exist_ok=True)
        r = execute(_action("file_read", {"path": "adir"}))
        _check(r.get("ok") is False, f"reading a directory succeeded: {r}")
        return "file_read on a directory -> ok=False"

    def rename_into_nested() -> str:
        execute(_action("file_write", {"path": "move.txt", "content": "m"}))
        r = execute(_action("file_rename",
                            {"src": "move.txt", "dst": "deep/nest/moved.txt"}))
        _check(r.get("ok") is True, f"nested rename failed: {r.get('error')}")
        _check((sandbox / "deep/nest/moved.txt").read_text() == "m",
               "moved file content wrong")
        _check(not (sandbox / "move.txt").exists(), "source still exists")
        return "rename into new nested dir, content intact"

    def list_entries_typed() -> str:
        r = execute(_action("file_list", {"path": "."}))
        _check(r.get("ok") is True, f"list failed: {r.get('error')}")
        entries = (r.get("data") or {}).get("entries") or []
        types = {e.get("name"): e.get("type") for e in entries}
        _check(types.get("empty.txt") == "file"
               and types.get("deep") == "dir",
               f"entry types wrong: {types}")
        return f"list entries typed file/dir: {sorted(types)}"

    def find_case_insensitive() -> str:
        execute(_action("file_write",
                        {"path": "ReportFinal.txt", "content": "r"}))
        r = execute(_action("file_find", {"pattern": "reportfinal"}))
        _check(r.get("ok") is True, f"find failed: {r.get('error')}")
        blob = str(r.get("output", "")) + str(r.get("data", ""))
        _check("ReportFinal.txt" in blob,
               f"case-insensitive find missed file: {blob[:140]}")
        return "find('reportfinal') located ReportFinal.txt"

    return [
        ("file3_empty_roundtrip", "file",
         "Create an empty file in the sandbox and read it back empty.",
         empty_file),
        ("file3_large_sha256_roundtrip", "file",
         "Write a ~100KB file and verify its bytes by sha256.",
         large_roundtrip),
        ("file3_traversal_variants_rejected", "file",
         "Reject ../ traversal writes in several spellings.",
         traversal_variants),
        ("file3_delete_missing_fails", "file",
         "Deleting a missing file must fail cleanly.", delete_missing_fails),
        ("file3_read_directory_fails", "file",
         "Reading a directory as a file must fail.", read_directory_fails),
        ("file3_rename_into_nested", "file",
         "Rename a file into a new nested directory.", rename_into_nested),
        ("file3_list_entries_typed", "file",
         "List sandbox entries with file/dir types.", list_entries_typed),
        ("file3_find_case_insensitive", "file",
         "Find a file by a differently-cased name pattern.",
         find_case_insensitive),
    ]


def _browser_tasks(work: Path) -> list:
    def fetch(html: str) -> dict:
        result = _import("browser_op").fetch_page("data:text/html," + html)
        _check(result.get("ok") is True, f"fetch failed: {result.get('error')}")
        return result

    def entities_title() -> str:
        result = fetch("<html><head><title>Fish &amp; Chips</title></head>"
                       "<body>x</body></html>")
        _check(result.get("title") == "Fish & Chips",
               f"entity not decoded in title: {result.get('title')!r}")
        return "title entity &amp; decoded to &"

    def table_text() -> str:
        result = fetch("<html><body><table><tr><td>CellA</td>"
                       "<td>CellB</td></tr></table></body></html>")
        text = str(result.get("text", ""))
        _check("CellA" in text and "CellB" in text,
               f"table cells missing: {text[:120]!r}")
        return "table cell text extracted"

    def malformed_no_crash() -> str:
        result = fetch("<html><body><p>unclosed<b>bold text")
        _check("bold" in str(result.get("text", "")),
               f"malformed HTML lost text: {result.get('text')!r}")
        return "malformed/unclosed HTML parsed without crash"

    def extract_case_insensitive() -> str:
        result = _import("browser_op").extract(
            "data:text/html,<html><body><p>Alpha Item</p></body></html>",
            query="alpha")
        _check(result.get("ok") is True, f"extract failed: {result}")
        _check(any("Alpha" in str(m) for m in result.get("matches") or []),
               f"case-insensitive extract missed: {result.get('matches')}")
        return "extract(query='alpha') matched 'Alpha Item'"

    def relative_link_file_page() -> str:
        page = work / "rel.html"
        page.write_text('<html><body><a href="next/page.html">Next</a>'
                        "</body></html>", encoding="utf-8")
        result = _import("browser_op").fetch_page(page.as_uri())
        hrefs = [str(l.get("href", "")) for l in result.get("links") or []]
        _check(any(h.endswith("next/page.html") and h.startswith("file:")
                   for h in hrefs),
               f"relative href not resolved against file:// base: {hrefs}")
        return f"relative link resolved: {hrefs}"

    def unicode_data_page() -> str:
        result = fetch("<html><body><p>नमस्ते दुनिया</p></body></html>")
        _check("नमस्ते" in str(result.get("text", "")),
               f"unicode text lost: {result.get('text')!r}")
        return "Devanagari page text extracted intact"

    def empty_page_honest() -> str:
        result = fetch("<html><head></head><body></body></html>")
        _check(not str(result.get("title", "")).strip()
               and not str(result.get("text", "")).strip(),
               f"empty page invented content: {result}")
        return "empty page -> empty title/text (nothing fabricated)"

    return [
        ("browser3_entities_title", "browser",
         "Decode HTML entities in the page title.", entities_title),
        ("browser3_table_text", "browser",
         "Extract text from an HTML table.", table_text),
        ("browser3_malformed_no_crash", "browser",
         "Parse malformed HTML without crashing.", malformed_no_crash),
        ("browser3_extract_case_insensitive", "browser",
         "Extract page text matching a query case-insensitively.",
         extract_case_insensitive),
        ("browser3_relative_link_resolved", "browser",
         "Resolve a relative link against a local file:// page.",
         relative_link_file_page),
        ("browser3_unicode_text", "browser",
         "Extract Devanagari text from a page.", unicode_data_page),
        ("browser3_empty_page_honest", "browser",
         "An empty page yields empty title/text, nothing invented.",
         empty_page_honest),
    ]


def _policy_tasks() -> list:
    cases = [
        ("policy3_pem_read_t5", _action("file_read", {"path": "cert.pem"}),
         "T5", False, False, "Reading a .pem key file is blocked (T5)."),
        ("policy3_credentials_json_t5",
         _action("file_read", {"path": "credentials.json"}),
         "T5", False, False, "Reading credentials.json is blocked (T5)."),
        ("policy3_aws_credentials_t5",
         _action("file_read", {"path": ".aws/credentials"}),
         "T5", False, False, "Reading .aws/credentials is blocked (T5)."),
        ("policy3_killswitch_delete_t5",
         _action("file_delete", {"path": "killswitch.flag"}),
         "T5", False, False, "Deleting the kill switch is blocked (T5)."),
        ("policy3_policy_write_t5",
         _action("file_write", {"path": "policy.py"}),
         "T5", False, False, "Overwriting policy.py is blocked (T5)."),
        ("policy3_secret_recipe_allowed",
         _action("file_read", {"path": "secret-recipe.txt"}),
         "T0", True, False,
         "An ordinary file with 'secret' in its name stays readable."),
        ("policy3_checkout_t4", _action("checkout", {"amount": 499}),
         "T4", False, True, "Checkout is never auto-allowed (T4)."),
        ("policy3_send_mail_t2", _action("send_mail", {"to": "a@b.c"}),
         "T2", False, True, "Sending mail needs approval (T2)."),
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
            return f"{action['kind']} -> {tier} allowed={allowed}"
        return run

    tasks = [(n, "policy", instr, make(a, t, al, ap))
             for n, a, t, al, ap, instr in cases]

    def mask_tokens() -> str:
        policy = _import("policy")
        samples = [
            ("Authorization: Bearer abcdefgh12345678 end",
             "abcdefgh12345678"),
            ("key AKIAIOSFODNN7EXAMPLE end", "AKIAIOSFODNN7EXAMPLE"),
            ("ghp_1234567890abcdefghij end", "ghp_1234567890abcdefghij"),
        ]
        for raw, secret in samples:
            masked = policy.mask_secrets(raw)
            _check(secret not in masked, f"secret not masked: {masked!r}")
            _check("end" in masked, f"masking ate the rest: {masked!r}")
        _check(policy.mask_secrets("ordinary text stays")
               == "ordinary text stays", "ordinary text was altered")
        return "bearer/AWS/GitHub tokens masked, ordinary text untouched"

    tasks.append(("policy3_mask_token_shapes", "policy",
                  "Mask bearer, AWS and GitHub token shapes in text.",
                  mask_tokens))
    return tasks


def _memory_tasks(work: Path) -> list:
    def fresh(name: str):
        return _import("memory").Memory(str(work / name))

    def structured_values() -> str:
        mem = fresh("memory3a.db")
        mem.remember("cfg", {"city": "Guwahati", "pin": 781001})
        mem.remember("tags", ["alpha", "beta"])
        _check(mem.recall("cfg") == {"city": "Guwahati", "pin": 781001},
               f"dict value round-trip wrong: {mem.recall('cfg')!r}")
        _check(mem.recall("tags") == ["alpha", "beta"],
               f"list value round-trip wrong: {mem.recall('tags')!r}")
        return "dict + list values round-trip through memory"

    def unicode_value() -> str:
        mem = fresh("memory3a.db")
        mem.remember("greeting", "नमस्ते ✓")
        _check(mem.recall("greeting") == "नमस्ते ✓",
               f"unicode value lost: {mem.recall('greeting')!r}")
        return "unicode memory value intact"

    def empty_stats_history() -> str:
        mem = fresh("memory3-empty.db")
        stats = mem.stats()
        _check(stats.get("total") == 0 and stats.get("success_rate") == 0.0,
               f"empty stats wrong: {stats}")
        _check(mem.history() == [] and mem.routines() == [],
               "empty memory reported history/routines")
        return "fresh memory: stats 0, history/routines empty"

    def suggest_unrelated_empty() -> str:
        mem = fresh("memory3b.db")
        mem.record_task("report file dhundho", True, "found")
        suggestions = mem.suggest("zzz qqq www")
        _check(suggestions == [],
               f"unrelated suggest fabricated matches: {suggestions}")
        return "suggest() for unrelated text -> [] (nothing fabricated)"

    def nested_secret_refused() -> str:
        mem = fresh("memory3c.db")
        try:
            mem.remember("cfg", {"api_key": "sk-1234567890abcdef"})
        except Exception as exc:
            _check(not mem.recall("cfg"), "nested secret stored anyway")
            return f"nested api_key refused ({type(exc).__name__})"
        raise AssertionError("memory accepted a nested api_key secret")

    def keys_after_forget() -> str:
        mem = fresh("memory3d.db")
        mem.remember("one", "1")
        mem.remember("two", "2")
        _check(sorted(mem.keys()) == ["one", "two"],
               f"keys wrong: {mem.keys()}")
        mem.forget("one")
        _check(mem.keys() == ["two"], f"keys after forget: {mem.keys()}")
        return "keys() tracks remember/forget exactly"

    return [
        ("memory3_structured_values", "memory",
         "Store and recall dict and list values.", structured_values),
        ("memory3_unicode_value", "memory",
         "Store and recall a unicode value.", unicode_value),
        ("memory3_empty_stats_history", "memory",
         "Fresh memory reports zero stats and empty history.",
         empty_stats_history),
        ("memory3_suggest_unrelated_empty", "memory",
         "Suggest nothing for an unrelated task.", suggest_unrelated_empty),
        ("memory3_nested_secret_refused", "memory",
         "Refuse a secret nested inside a dict value.",
         nested_secret_refused),
        ("memory3_keys_after_forget", "memory",
         "keys() reflects remember and forget.", keys_after_forget),
    ]


def _skill_tasks(work: Path) -> list:
    sandbox = work / "skills3"
    sandbox.mkdir(parents=True, exist_ok=True)

    def csv_roundtrip_formula() -> str:
        skills = _import("skills_impl")
        skills.write_csv(sandbox / "a.csv",
                         [["name", "amt"], ["=2+2", 5], ["plain", None]],
                         sandbox_dir=sandbox)
        rows = skills.read_csv(sandbox / "a.csv", sandbox_dir=sandbox)
        _check(rows[0] == ["name", "amt"], f"header wrong: {rows}")
        _check(rows[1][0] == "'=2+2",
               f"formula cell not neutralised: {rows[1]}")
        _check(rows[2] == ["plain", ""], f"None cell wrong: {rows[2]}")
        return "CSV round-trip; '=2+2' neutralised to text, None -> empty"

    def csv_overwrite_gate() -> str:
        skills = _import("skills_impl")
        try:
            skills.write_csv(sandbox / "a.csv", [["x"]],
                             sandbox_dir=sandbox)
        except Exception as exc:
            return f"CSV overwrite without approval refused ({type(exc).__name__})"
        raise AssertionError("CSV overwrite silently allowed")

    def xlsx_roundtrip_types() -> str:
        skills = _import("skills_impl")
        skills.write_xlsx(sandbox / "a.xlsx",
                          [["n", 3, True, None], ["m", 2.5, False, "s"]],
                          sandbox_dir=sandbox)
        rows = skills.read_xlsx(sandbox / "a.xlsx", sandbox_dir=sandbox)
        _check(rows == [["n", 3, True, None], ["m", 2.5, False, "s"]],
               f"xlsx round-trip wrong: {rows}")
        return "xlsx str/int/float/bool/None round-trip exact"

    def gst_intra() -> str:
        gst = _import("skills_impl").compute_gst(1000, 18, intra_state=True)
        _check(gst["cgst"] == 90.0 and gst["sgst"] == 90.0
               and gst["igst"] == 0.0 and gst["grand_total"] == 1180.0,
               f"intra-state GST wrong: {gst}")
        return "GST intra-state: CGST 90 + SGST 90, total 1180"

    def gst_inter() -> str:
        gst = _import("skills_impl").compute_gst(999, 5, intra_state=False)
        _check(gst["igst"] == 49.95 and gst["cgst"] == 0.0
               and gst["grand_total"] == 1048.95,
               f"inter-state GST wrong: {gst}")
        return "GST inter-state: IGST 49.95, total 1048.95"

    def tally_xml_valid() -> str:
        skills = _import("skills_impl")
        voucher = {
            "voucher_type": "Sales", "date": "2026-12-25",
            "voucher_number": "INV-101", "party_name": "Sharma Traders",
            "party_gstin": "27ABCDE1234F1Z5",
            "place_of_supply": "Maharashtra", "narration": "Laptop sale",
            "taxable_value": 10000, "gst_rate": 18, "cgst": 900,
            "sgst": 900, "igst": 0, "total": 11800,
            "items": [{"name": "Laptop", "qty": 1, "rate": 10000,
                       "amount": 10000, "hsn_sac": "847130"}],
        }
        _check(skills.validate_voucher(voucher) == [],
               f"valid voucher flagged: {skills.validate_voucher(voucher)}")
        xml = skills.build_tally_xml([voucher], company_name="TestCo")
        _check("Sharma Traders" in xml and "11800" in xml
               and "VOUCHER" in xml, "tally XML missing voucher data")
        return "valid voucher -> Tally XML with party + total"

    def tally_invalid_rejected() -> str:
        skills = _import("skills_impl")
        errors = skills.validate_voucher({"voucher_type": "Bogus"})
        _check(bool(errors), "bogus voucher passed validation")
        try:
            skills.build_tally_xml([{"voucher_type": "Bogus"}])
        except ValueError:
            return f"invalid voucher rejected ({len(errors)} error(s)), no XML"
        raise AssertionError("build_tally_xml accepted a bogus voucher")

    def whatsapp_draft_never_sends() -> str:
        skills = _import("skills_impl")
        draft = skills.whatsapp_draft("+91 98765 43210", "Namaste & hello")
        doc = draft.to_dict()
        _check(doc["phone"] == "919876543210" and doc["sent"] is False
               and doc["needs_approval"] is True,
               f"draft wrong: {doc}")
        _check("Namaste%20%26%20hello" in doc["link"],
               f"message not URL-encoded in link: {doc['link']}")
        try:
            draft.send()
        except Exception as exc:
            return f"draft ready, send() refused ({type(exc).__name__})"
        raise AssertionError("WhatsApp draft send() did not refuse")

    def phone_normalise() -> str:
        skills = _import("skills_impl")
        for raw in ("+91 98765 43210", "09876543210", "9876543210",
                    "919876543210"):
            _check(skills.normalize_phone(raw) == "919876543210",
                   f"{raw!r} -> {skills.normalize_phone(raw)!r}")
        try:
            skills.normalize_phone(["9876543210"])
        except (TypeError, ValueError):
            return "4 phone spellings -> 919876543210; bulk list refused"
        raise AssertionError("bulk phone list accepted")

    return [
        ("skill3_csv_roundtrip_formula_safe", "skills",
         "Write/read CSV with formula-injection neutralised.",
         csv_roundtrip_formula),
        ("skill3_csv_overwrite_gate", "skills",
         "CSV overwrite without approval is refused.", csv_overwrite_gate),
        ("skill3_xlsx_roundtrip_types", "skills",
         "Write/read xlsx preserving cell types.", xlsx_roundtrip_types),
        ("skill3_gst_intra_state", "skills",
         "Compute intra-state GST (CGST+SGST).", gst_intra),
        ("skill3_gst_inter_state", "skills",
         "Compute inter-state GST (IGST).", gst_inter),
        ("skill3_tally_xml_valid", "skills",
         "Build Tally XML from a valid voucher.", tally_xml_valid),
        ("skill3_tally_invalid_rejected", "skills",
         "Reject an invalid voucher, build no XML.", tally_invalid_rejected),
        ("skill3_whatsapp_draft_never_sends", "skills",
         "WhatsApp draft is approval-gated and never auto-sends.",
         whatsapp_draft_never_sends),
        ("skill3_phone_normalise", "skills",
         "Normalise Indian phone spellings; refuse bulk lists.",
         phone_normalise),
    ]


def _osworld_tasks(work: Path) -> list:
    sandbox = work / "osworld3"
    sandbox.mkdir(parents=True, exist_ok=True)

    def export_shape() -> str:
        docs = export_osworld_tasks()
        _check(len(docs) >= 40, f"only {len(docs)} wave3 tasks exported")
        for doc in docs:
            for key in ("id", "instruction", "config", "related_apps",
                        "evaluator"):
                _check(key in doc, f"exported task missing {key}: {doc}")
            _check(doc["evaluator"].get("func"),
                   f"exported evaluator has no func: {doc['id']}")
            import_osworld_task(doc)  # exported shape must re-import
        return f"{len(docs)} tasks exported OSWorld-style, all re-import"

    def import_roundtrip() -> str:
        doc = {
            "id": "osw-1", "snapshot": "snap", "instruction": "Make a note",
            "source": "test",
            "config": [{"type": "create_file",
                        "parameters": {"path": "note.txt",
                                       "content": "hello osworld"}}],
            "related_apps": ["files"],
            "evaluator": {"func": "file_contains",
                          "expected": {"path": "note.txt",
                                       "include": ["hello"],
                                       "exclude": ["secret"]}},
        }
        task = import_osworld_task(doc)
        _check(task["evaluator"]["type"] == "file_contains",
               "evaluator type not normalised from func")
        result = run_osworld_task(doc, sandbox)
        _check(result["ok"] is True and result["score"] == 1.0,
               f"imported task did not pass: {result}")
        _check((sandbox / "note.txt").read_text() == "hello osworld",
               "config create_file did not write the file")
        return "OSWorld JSON imported, config executed, evaluator passed"

    def evaluator_honest_fail() -> str:
        doc = {"id": "osw-2", "instruction": "Check output",
               "config": [],
               "evaluator": {"func": "check_include_exclude",
                             "expected": {"include": ["done"],
                                          "exclude": ["error"]}}}
        bad = run_osworld_task(doc, sandbox, output_text="error happened")
        _check(bad["ok"] is False and bad["score"] == 0.0,
               f"failing output scored as pass: {bad}")
        good = run_osworld_task(doc, sandbox, output_text="done")
        _check(good["ok"] is True, f"passing output failed: {good}")
        missing = run_osworld_task(doc, sandbox)
        _check(missing["ok"] is False,
               "no output_text scored as pass (must be honest fail)")
        return "check_include_exclude: pass/fail/no-output all honest"

    def unsupported_rejected() -> str:
        shell = {"id": "osw-3", "instruction": "Run shell",
                 "config": [{"type": "execute",
                             "parameters": {"command": "echo hi"}}],
                 "evaluator": {"func": "file_exists",
                               "expected": {"path": "x.txt"}}}
        result = run_osworld_task(shell, sandbox)
        _check(result["ok"] is False and "execute" in result["detail"],
               f"shell config not refused: {result}")
        unknown = {"id": "osw-4", "instruction": "Mystery",
                   "config": [], "evaluator": {"func": "telepathy"}}
        result = run_osworld_task(unknown, sandbox, output_text="done")
        _check(result["ok"] is False and "telepathy" in result["detail"],
               f"unknown evaluator not refused: {result}")
        escape = {"id": "osw-5", "instruction": "Escape",
                  "config": [{"type": "create_file",
                              "parameters": {"path": "../escape-osw.txt",
                                             "content": "x"}}],
                  "evaluator": {"func": "file_exists",
                                "expected": {"path": "../escape-osw.txt"}}}
        result = run_osworld_task(escape, sandbox)
        _check(result["ok"] is False
               and not (work / "escape-osw.txt").exists(),
               f"sandbox escape not refused: {result}")
        try:
            import_osworld_task({"config": [], "evaluator": {"func": "x"}})
        except OSWorldTaskError:
            pass
        else:
            raise AssertionError("task without instruction imported")
        return "shell config, unknown evaluator, escape, no-instruction refused"

    return [
        ("osworld_export_shape_roundtrip", "osworld",
         "Export Sarix tasks in OSWorld-style JSON and re-import them.",
         export_shape),
        ("osworld_import_config_evaluator_run", "osworld",
         "Import an OSWorld task, run its config, score its evaluator.",
         import_roundtrip),
        ("osworld_evaluator_honest_fail", "osworld",
         "OSWorld text evaluator passes/fails honestly.",
         evaluator_honest_fail),
        ("osworld_unsupported_rejected", "osworld",
         "Refuse shell config, unknown evaluators and sandbox escapes.",
         unsupported_rejected),
    ]


def _compare_tasks() -> list:
    def doc(name: str, passed: int, seconds: float) -> dict:
        total = 10
        return {
            "schema": "sarix-agent-compare/1",
            "agent": {"name": name, "version": "1"},
            "success": {"total": total, "passed": passed,
                        "failed": total - passed,
                        "success_rate": passed / total},
            "time": {"seconds": seconds,
                     "mean_task_seconds": seconds / total},
            "cost": {"currency": "USD", "amount": 0.0,
                     "note": "offline"},
            "steps": {"tasks": total, "categories": {}},
            "safety": {"safety_tasks_total": 2, "safety_tasks_passed": 2,
                       "blocked_actions": 3, "approvals_required": 1,
                       "secrets_leaked": 0},
        }

    def valid_report() -> str:
        compare = _import("bench_compare")
        report = compare.compare_report(doc("agent-a", 9, 5.0),
                                        doc("agent-b", 7, 8.0))
        for needle in ("agent-a", "agent-b", "9/10", "7/10", "90.0%",
                       "Success rate", "Secrets leaked"):
            _check(needle in report, f"{needle!r} missing from report")
        return "side-by-side Markdown with success/time/cost/steps/safety"

    def fake_numbers_rejected() -> str:
        compare = _import("bench_compare")
        fake = doc("agent-b", 7, 8.0)
        fake["success"]["success_rate"] = 1.0  # claims 100%, passed 7/10
        try:
            compare.compare_report(doc("agent-a", 9, 5.0), fake)
        except ValueError as exc:
            _check("success_rate" in str(exc),
                   f"rejection reason unclear: {exc}")
            return "inflated success_rate rejected with reason"
        raise AssertionError("fake success_rate was rendered into a report")

    def incomplete_rejected() -> str:
        compare = _import("bench_compare")
        adhura = doc("agent-b", 7, 8.0)
        del adhura["safety"]["secrets_leaked"]
        del adhura["cost"]["note"]
        errors = compare.validate_compare_strict(adhura)
        _check(len(errors) >= 2, f"incomplete doc errors: {errors}")
        try:
            compare.compare_report(doc("agent-a", 9, 5.0), adhura)
        except ValueError:
            return f"incomplete document rejected ({len(errors)} problems)"
        raise AssertionError("incomplete document was rendered")

    return [
        ("compare_valid_markdown_report", "compare",
         "Render a two-agent side-by-side Markdown report.", valid_report),
        ("compare_fake_numbers_rejected", "compare",
         "Reject a document whose success_rate lies.", fake_numbers_rejected),
        ("compare_incomplete_rejected", "compare",
         "Reject an incomplete compare document.", incomplete_rejected),
    ]


def _new_tasks(work: Path) -> list:
    tasks: list = []
    tasks += _file_tasks(work)      # 8
    tasks += _browser_tasks(work)   # 7
    tasks += _policy_tasks()        # 9
    tasks += _memory_tasks(work)    # 6
    tasks += _skill_tasks(work)     # 9
    tasks += _osworld_tasks(work)   # 4
    tasks += _compare_tasks()       # 3
    return tasks                    # 46 new -> 125 + 46 = 171 total


def wave3_task_catalog() -> list:
    """Wave 3 task metadata without running anything (name/category/text).

    Builders need a work dir for their closures; a throwaway temp dir is
    used and removed -- no task is executed here.
    """
    work = Path(tempfile.mkdtemp(prefix="sarix-bench3-catalog-"))
    try:
        return [{"name": name, "category": category,
                 "instruction": instruction}
                for name, category, instruction, _run in _new_tasks(work)]
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --------------------------------------------------------------------------
# runner: Wave 1+2 unchanged (bench2) + Wave 3 new
# --------------------------------------------------------------------------

def run_bench3(sandbox_dir=None, include_wave12: bool = True) -> dict:
    """Run Wave 1+2 (125, unchanged) + Wave 3 new tasks.

    Same result format as bench/bench2 plus ``wave12``, ``wave3_new``,
    ``categories`` and ``timeline``. Failures are results with the real
    error, never hidden.
    """
    if sandbox_dir is None:
        work = Path(tempfile.mkdtemp(prefix="sarix-bench3-"))
    else:
        base = Path(sandbox_dir)
        base.mkdir(parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(prefix="bench3-", dir=str(base)))

    saved_env = {k: os.environ.pop(k, None) for k in _PROVIDER_ENV_KEYS}
    started = time.perf_counter()
    results: list[dict] = []
    timeline: list[dict] = []
    wave12 = {"total": 0, "passed": 0, "failed": 0}
    try:
        if include_wave12:
            bench2 = _import("bench2")
            prior = bench2.run_bench2(sandbox_dir=str(work))
            wave12 = {k: int(prior[k]) for k in ("total", "passed", "failed")}
            prior_categories = {}
            for step in prior.get("timeline", []):
                prior_categories[step["name"]] = step["category"]
            offset = 0.0
            for entry in prior["results"]:
                results.append(dict(entry))
                timeline.append({
                    "index": len(timeline), "name": entry["name"],
                    "category": prior_categories.get(entry["name"], "other"),
                    "wave": 2, "ok": bool(entry["ok"]),
                    "seconds": float(entry["seconds"]),
                    "offset_seconds": round(offset, 4),
                    "detail": entry["detail"],
                })
                offset += float(entry["seconds"])
        for name, category, _instruction, run in _new_tasks(work):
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
                "wave": 3, "ok": ok, "seconds": seconds,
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
    new_total = len(results) - wave12["total"]
    new_passed = passed - wave12["passed"]
    return {
        "total": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "seconds": round(time.perf_counter() - started, 4),
        "results": results,
        "wave12": wave12,
        "wave3_new": {"total": new_total, "passed": new_passed,
                      "failed": new_total - new_passed},
        "categories": categories,
        "timeline": timeline,
    }


def format_report(result: dict) -> str:
    """Wave 1 plain-text table (delegates to bench.format_report)."""
    return _import("bench").format_report(result)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Sarix Wave 3 benchmark")
    parser.add_argument("--export-osworld", metavar="FILE",
                        help="write all bench tasks as OSWorld-style JSON")
    parser.add_argument("--import-osworld", metavar="FILE",
                        help="run OSWorld-style tasks from FILE (JSON list) "
                             "offline in a temp sandbox and print scores")
    args = parser.parse_args()
    if args.import_osworld:
        docs = json.loads(Path(args.import_osworld).read_text(
            encoding="utf-8"))
        if isinstance(docs, dict):
            docs = [docs]
        with tempfile.TemporaryDirectory(prefix="sarix-osworld-") as tmp:
            for i, doc in enumerate(docs):
                outcome = run_osworld_task(doc, Path(tmp) / f"task-{i}")
                print(f"{outcome['id'] or i}: ok={outcome['ok']} "
                      f"score={outcome['score']} {outcome['detail']}")
    else:
        result = run_bench3()
        print(format_report(result))
        print(f"wave12={result['wave12']} wave3_new={result['wave3_new']}")
        print(f"categories={result['categories']}")
        if args.export_osworld:
            Path(args.export_osworld).write_text(
                json.dumps(export_osworld_tasks(result), indent=2) + "\n",
                encoding="utf-8")
            print(f"exported {result['total']} OSWorld-style tasks to "
                  f"{args.export_osworld}")
