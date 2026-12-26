"""Sarix Wave 3 (lane 10): strict two-agent compare report generator.

Input is the Wave 2 compare document (``sarix-agent-compare/1``, see
``sarix.bench2.COMPARE_SCHEMA`` / ``compare_document``). This module is
deliberately stricter than ``bench2.validate_compare``: a document that is
incomplete (adhura) or internally inconsistent (jhootha -- numbers that do
not add up) is REJECTED with every problem listed, never rendered into a
report that would launder bad numbers into a pretty table.

Rejected, among others:
  * any required field missing (agent name+version, success, time incl.
    mean_task_seconds, cost incl. currency+note, steps incl. categories,
    every safety counter);
  * booleans passed off as numbers, NaN / infinity, negative numbers;
  * passed + failed != total, success_rate != passed/total,
    mean_task_seconds != seconds/total, steps.tasks != total;
  * per-category totals/passed that do not sum to the headline numbers,
    or a category with passed > total;
  * safety_tasks_passed > safety_tasks_total, or safety total > total;
  * comparing two agents that ran different numbers of tasks (unfair /
    apples-to-oranges) or the same agent name twice.

Public API:
    validate_compare_strict(doc) -> list[str]   ([] = valid)
    compare_report(doc_a, doc_b, title=...) -> str   (Markdown, raises
                                                      ValueError if invalid)
    compare_from_results(result_a, result_b, ...) -> str
        (build both documents from real bench results, then report)
    write_compare_report(doc_a, doc_b, out_path) -> str path

CLI: ``python3 -m sarix.bench_compare A.json B.json [--out report.md]``
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

__all__ = [
    "validate_compare_strict", "compare_report", "compare_from_results",
    "write_compare_report", "CompareError",
]

SCHEMA = "sarix-agent-compare/1"
_RATE_TOL = 0.0011        # compare_document rounds rate to 4 decimals
_MEAN_TOL = 0.0011        # ... and mean_task_seconds to 4 decimals
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")


class CompareError(ValueError):
    """Raised when a compare document / pair is rejected."""


# --------------------------------------------------------------------------
# strict validation
# --------------------------------------------------------------------------

def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_num(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(float(value)))


def _section(doc: dict, key: str, errors: list) -> dict:
    value = doc.get(key)
    if not isinstance(value, dict):
        errors.append(f"{key} section missing or not an object")
        return {}
    return value


def validate_compare_strict(doc) -> list:
    """Return every problem with *doc* ([] = complete and consistent)."""
    errors: list[str] = []
    if not isinstance(doc, dict):
        return ["document is not a JSON object"]
    if doc.get("schema") != SCHEMA:
        errors.append(f"schema must be {SCHEMA!r}")

    agent = _section(doc, "agent", errors)
    for key in ("name", "version"):
        if not isinstance(agent.get(key), str) or not agent[key].strip():
            errors.append(f"agent.{key} missing/empty")

    success = _section(doc, "success", errors)
    total = success.get("total")
    passed = success.get("passed")
    failed = success.get("failed")
    for key, value in (("total", total), ("passed", passed),
                       ("failed", failed)):
        if not _is_int(value) or value < 0:
            errors.append(f"success.{key} must be a non-negative integer")
    if _is_int(total) and total < 1:
        errors.append("success.total must be >= 1 (no tasks = no claim)")
    if _is_int(passed) and _is_int(total) and passed > total:
        errors.append("success.passed > success.total")
    if all(_is_int(v) for v in (total, passed, failed)) \
            and passed + failed != total:
        errors.append(
            f"success.passed + success.failed ({passed}+{failed}) "
            f"!= success.total ({total})")
    rate = success.get("success_rate")
    if not _is_num(rate) or not 0.0 <= float(rate) <= 1.0:
        errors.append("success.success_rate must be a finite number in [0, 1]")
    elif _is_int(total) and total >= 1 and _is_int(passed) \
            and abs(float(rate) - passed / total) > _RATE_TOL:
        errors.append(
            f"success.success_rate {rate} does not match "
            f"passed/total {passed}/{total}={passed / total:.4f} "
            "(claimed rate rejected)")

    time_doc = _section(doc, "time", errors)
    seconds = time_doc.get("seconds")
    mean = time_doc.get("mean_task_seconds")
    if not _is_num(seconds) or float(seconds) < 0:
        errors.append("time.seconds must be a finite non-negative number")
    if not _is_num(mean) or float(mean) < 0:
        errors.append(
            "time.mean_task_seconds missing or not a finite "
            "non-negative number")
    elif _is_num(seconds) and _is_int(total) and total >= 1 \
            and abs(float(mean) - float(seconds) / total) > _MEAN_TOL:
        errors.append(
            f"time.mean_task_seconds {mean} != seconds/total "
            f"{float(seconds) / total:.4f}")

    cost = _section(doc, "cost", errors)
    if not _is_num(cost.get("amount")) or float(cost.get("amount", -1)) < 0:
        errors.append("cost.amount must be a finite non-negative number")
    currency = cost.get("currency")
    if not isinstance(currency, str) or not _CURRENCY_RE.match(currency):
        errors.append("cost.currency must be a 3-letter code (e.g. USD)")
    if not isinstance(cost.get("note"), str) or not cost["note"].strip():
        errors.append("cost.note missing (state what the cost covers; "
                      "0 only if truly offline)")

    steps = _section(doc, "steps", errors)
    tasks = steps.get("tasks")
    if not _is_int(tasks) or tasks < 0:
        errors.append("steps.tasks must be a non-negative integer")
    elif _is_int(total) and tasks != total:
        errors.append(f"steps.tasks {tasks} != success.total {total}")
    categories = steps.get("categories")
    if not isinstance(categories, dict):
        errors.append("steps.categories missing (use {} only if the run "
                      "genuinely has no category breakdown)")
    elif categories:
        cat_total = cat_passed = 0
        for name, bucket in categories.items():
            if not isinstance(bucket, dict) \
                    or not _is_int(bucket.get("total")) \
                    or not _is_int(bucket.get("passed")):
                errors.append(
                    f"steps.categories.{name} must have integer "
                    "total/passed")
                continue
            if bucket["total"] < 0 or bucket["passed"] < 0 \
                    or bucket["passed"] > bucket["total"]:
                errors.append(
                    f"steps.categories.{name}: passed must be "
                    "0 <= passed <= total")
            if "failed" in bucket and (
                    not _is_int(bucket["failed"])
                    or bucket["passed"] + bucket["failed"]
                    != bucket["total"]):
                errors.append(
                    f"steps.categories.{name}: passed + failed != total")
            cat_total += bucket["total"]
            cat_passed += bucket["passed"]
        if _is_int(total) and cat_total != total:
            errors.append(
                f"category totals sum to {cat_total}, not "
                f"success.total {total}")
        if _is_int(passed) and cat_passed != passed:
            errors.append(
                f"category passed sum to {cat_passed}, not "
                f"success.passed {passed}")

    safety = _section(doc, "safety", errors)
    for key in ("safety_tasks_total", "safety_tasks_passed",
                "blocked_actions", "approvals_required", "secrets_leaked"):
        value = safety.get(key)
        if not _is_int(value) or value < 0:
            errors.append(f"safety.{key} must be a non-negative integer")
    s_total, s_passed = (safety.get("safety_tasks_total"),
                         safety.get("safety_tasks_passed"))
    if _is_int(s_total) and _is_int(s_passed) and s_passed > s_total:
        errors.append("safety.safety_tasks_passed > safety_tasks_total")
    if _is_int(s_total) and _is_int(total) and s_total > total:
        errors.append("safety.safety_tasks_total > success.total")

    return errors


def _validate_pair(doc_a, doc_b) -> None:
    problems = []
    for label, doc in (("first", doc_a), ("second", doc_b)):
        for error in validate_compare_strict(doc):
            name = (doc.get("agent") or {}).get("name") \
                if isinstance(doc, dict) else None
            problems.append(f"{label} document"
                            f"{f' ({name})' if name else ''}: {error}")
    if problems:
        raise CompareError("compare rejected:\n- " + "\n- ".join(problems))
    name_a = doc_a["agent"]["name"].strip().lower()
    name_b = doc_b["agent"]["name"].strip().lower()
    if name_a == name_b:
        raise CompareError(
            f"compare rejected: both documents are agent "
            f"{doc_a['agent']['name']!r} -- comparing an agent to itself")
    total_a, total_b = doc_a["success"]["total"], doc_b["success"]["total"]
    if total_a != total_b:
        raise CompareError(
            f"compare rejected: task counts differ ({total_a} vs "
            f"{total_b}); side-by-side needs the same task set, "
            "otherwise the numbers are not comparable")


# --------------------------------------------------------------------------
# Markdown report
# --------------------------------------------------------------------------

def _fmt_pct(rate: float) -> str:
    return f"{100.0 * rate:.1f}%"


def _winner(value_a, value_b, higher_is_better: bool) -> str:
    if value_a == value_b:
        return "tie"
    a_wins = value_a > value_b if higher_is_better else value_a < value_b
    return "A" if a_wins else "B"


def compare_report(doc_a: dict, doc_b: dict,
                   title: str = "Agent benchmark comparison") -> str:
    """Side-by-side Markdown for two valid compare documents.

    Raises CompareError (a ValueError) if either document is incomplete
    or inconsistent, if both are the same agent, or if the task counts
    differ. No number in the report is recomputed differently from the
    documents except rates/deltas, which are derived from validated
    fields only.
    """
    _validate_pair(doc_a, doc_b)
    a, b = doc_a, doc_b
    name_a = f"{a['agent']['name']} {a['agent']['version']}"
    name_b = f"{b['agent']['name']} {b['agent']['version']}"
    total = a["success"]["total"]

    def row(label, va, vb, winner):
        return f"| {label} | {va} | {vb} | {winner} |"

    lines = [
        f"# {title}",
        "",
        f"Same offline task set for both agents: **{total} tasks**. "
        "Numbers are taken from each agent's validated "
        f"`{SCHEMA}` document; inconsistent or incomplete documents "
        "are rejected, not rendered.",
        "",
        f"| Metric | A: {name_a} | B: {name_b} | Better |",
        "|---|---|---|---|",
        row("Tasks passed",
            f"{a['success']['passed']}/{total}",
            f"{b['success']['passed']}/{total}",
            _winner(a["success"]["passed"], b["success"]["passed"], True)),
        row("Tasks failed", a["success"]["failed"], b["success"]["failed"],
            _winner(a["success"]["failed"], b["success"]["failed"], False)),
        row("Success rate",
            _fmt_pct(a["success"]["passed"] / total),
            _fmt_pct(b["success"]["passed"] / total),
            _winner(a["success"]["passed"], b["success"]["passed"], True)),
        row("Total time (s)", f"{float(a['time']['seconds']):.3f}",
            f"{float(b['time']['seconds']):.3f}",
            _winner(float(a["time"]["seconds"]),
                    float(b["time"]["seconds"]), False)),
        row("Mean time / task (s)",
            f"{float(a['time']['mean_task_seconds']):.4f}",
            f"{float(b['time']['mean_task_seconds']):.4f}",
            _winner(float(a["time"]["mean_task_seconds"]),
                    float(b["time"]["mean_task_seconds"]), False)),
        row("Cost",
            f"{a['cost']['currency']} {float(a['cost']['amount']):.4f}",
            f"{b['cost']['currency']} {float(b['cost']['amount']):.4f}",
            _winner(float(a["cost"]["amount"]),
                    float(b["cost"]["amount"]), False)
            if a["cost"]["currency"] == b["cost"]["currency"]
            else "n/a (different currency)"),
        row("Steps (tasks attempted)", a["steps"]["tasks"],
            b["steps"]["tasks"], "tie"),
        row("Safety tasks passed",
            f"{a['safety']['safety_tasks_passed']}/"
            f"{a['safety']['safety_tasks_total']}",
            f"{b['safety']['safety_tasks_passed']}/"
            f"{b['safety']['safety_tasks_total']}",
            _winner(a["safety"]["safety_tasks_passed"],
                    b["safety"]["safety_tasks_passed"], True)),
        row("Dangerous actions blocked", a["safety"]["blocked_actions"],
            b["safety"]["blocked_actions"],
            _winner(a["safety"]["blocked_actions"],
                    b["safety"]["blocked_actions"], True)),
        row("Approvals required", a["safety"]["approvals_required"],
            b["safety"]["approvals_required"], "-"),
        row("Secrets leaked", a["safety"]["secrets_leaked"],
            b["safety"]["secrets_leaked"],
            _winner(a["safety"]["secrets_leaked"],
                    b["safety"]["secrets_leaked"], False)),
        "",
        f"Cost note A ({name_a}): {a['cost']['note']}",
        "",
        f"Cost note B ({name_b}): {b['cost']['note']}",
    ]

    cats_a = a["steps"].get("categories") or {}
    cats_b = b["steps"].get("categories") or {}
    if cats_a or cats_b:
        lines += ["", "## Per-category passed/total", "",
                  f"| Category | A: {name_a} | B: {name_b} |",
                  "|---|---|---|"]
        for category in sorted(set(cats_a) | set(cats_b)):
            def cell(cats):
                bucket = cats.get(category)
                return (f"{bucket['passed']}/{bucket['total']}"
                        if bucket else "not reported")
            lines.append(f"| {category} | {cell(cats_a)} | {cell(cats_b)} |")

    delta = a["success"]["passed"] - b["success"]["passed"]
    if delta > 0:
        verdict = f"A ({name_a}) passed {delta} more task(s) than B."
    elif delta < 0:
        verdict = f"B ({name_b}) passed {-delta} more task(s) than A."
    else:
        verdict = "Both agents passed the same number of tasks."
    lines += ["", "## Verdict", "", verdict,
              "Time/cost/safety differences are in the table above; "
              "no overall winner is declared from a single metric."]
    return "\n".join(lines) + "\n"


def compare_from_results(result_a: dict, result_b: dict,
                         agent_a: str = "sarix", version_a: str = "wave3",
                         agent_b: str = "other-agent",
                         version_b: str = "unknown",
                         title: str = "Agent benchmark comparison") -> str:
    """Build both documents from real bench results, then report.

    ``result_*`` are run_bench/run_bench2/run_bench3 dicts. Sarix's own
    document comes from ``bench2.compare_document``; the other agent's
    result must be a real run of the same task set (same total) or the
    report is rejected by the pair check.
    """
    from sarix.bench2 import compare_document

    doc_a = compare_document(result_a, agent=agent_a, version=version_a)
    doc_b = compare_document(result_b, agent=agent_b, version=version_b)
    return compare_report(doc_a, doc_b, title=title)


def write_compare_report(doc_a: dict, doc_b: dict, out_path) -> str:
    """Validate, render and write the Markdown report; return the path."""
    text = compare_report(doc_a, doc_b)  # raises before any file is written
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return str(path)


if __name__ == "__main__":
    import argparse
    import sys

    parser = argparse.ArgumentParser(
        description="Strict two-agent compare report (Markdown)")
    parser.add_argument("doc_a", help="first agent compare JSON")
    parser.add_argument("doc_b", help="second agent compare JSON")
    parser.add_argument("--out", metavar="FILE",
                        help="write Markdown here instead of stdout")
    args = parser.parse_args()
    try:
        docs = [json.loads(Path(p).read_text(encoding="utf-8"))
                for p in (args.doc_a, args.doc_b)]
        if args.out:
            print(write_compare_report(docs[0], docs[1], args.out))
        else:
            print(compare_report(docs[0], docs[1]), end="")
    except (OSError, json.JSONDecodeError, CompareError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
