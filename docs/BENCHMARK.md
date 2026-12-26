# Sarix Benchmark

**OpenSarix — Rule Every Screen.** Numbers you can rerun, not numbers
you have to trust.

The Sarix benchmark is **171 offline tasks** covering intent parsing,
policy decisions, sandboxed files, browser extraction, memory, skills,
safety, vision, routing, audit, OSWorld-style task format, and
agent-compare reporting. It runs with one command, touches no network,
and spends no model tokens:

```bash
python3 -m sarix.bench_osworld
```

## Measured result

| Metric | Result (26 Dec 2026, Linux, Python 3.12) |
|---|---|
| Tasks total | 171 |
| Tasks passed | 171 |
| Tasks failed | 0 |
| Wall time | ~0.5–1.0 s (printed by each run; varies by machine) |
| Test suite | 774 run, 773 passed, 1 skipped (env-gated live voice round-trip) |

Read this honestly: these are **offline module/file/policy tasks** run
against Sarix's own task set. They prove the core does what it claims
on the cases covered — they are not a score on the upstream OSWorld VM
benchmark, and no other agent has been run head-to-head on this set
yet (see "Compare report" below). A failed task is reported with its
real error, never skipped or rounded up.

Offline/local only: provider env keys (`NVIDIA_API_KEY`,
`GEMINI_API_KEY`, `OPENAI_API_KEY`, `OPENROUTER_API_KEY`,
`OLLAMA_HOST`) are cleared during every run and restored afterwards,
so a stray key can never turn a local task into a paid model call.

---

## How the suite is built (Wave 3)

## Task counts (real, measured 26 Dec 2026)

| Wave | Module | Tasks | Notes |
|---|---|---|---|
| 1 | `sarix/bench.py` | 52 | unchanged |
| 2 | `sarix/bench2.py` | +73 = 125 | unchanged; replay + compare format |
| 3 | `sarix/bench_osworld.py` | **+46 = 171** | this lane |

Wave 3 run measured in this lane: **171/171 passed, 0 failed,
~0.5–0.8 s** wall-clock on the build VM (`python3 -m sarix.bench_osworld`;
exact seconds vary per run and are printed by the run itself).
Existing 125 tasks were not modified — `run_bench3()` runs
`bench2.run_bench2()` unchanged and merges its results, then the 46 new
tasks. No existing file was edited for this lane.

Wave 3 new tasks by category: file 8, browser 7, policy 9, memory 6,
skills 9, osworld 4, compare 3. Combined categories: intent 23,
policy 29, file 25, browser 20, memory 17, skills 18, safety 10,
core 8, vision 6, router 5, osworld 4, compare 3, audit 3.

## Run it

```bash
python3 -m sarix.bench_osworld                 # 171-task table
python3 -m sarix.bench_osworld --export-osworld tasks.json
python3 -m sarix.bench_osworld --import-osworld tasks.json
python3 -m sarix.bench_compare a.json b.json [--out report.md]
python3 -m unittest tests.test_bench_wave3 -v
```

Python API:

```python
from sarix.bench_osworld import run_bench3, export_osworld_tasks
result = run_bench3()          # {total, passed, failed, seconds,
                               #  results, wave12, wave3_new,
                               #  categories, timeline}
docs = export_osworld_tasks(result)   # 171 OSWorld-style documents
```

## OSWorld-style task format

Import/export use the OSWorld task JSON shape:

```json
{
  "id": "sarix-file3_empty_roundtrip",
  "snapshot": null,
  "instruction": "Create an empty file in the sandbox and read it back empty.",
  "source": "sarix-bench",
  "config": [{"type": "sarix_bench_task",
              "parameters": {"name": "file3_empty_roundtrip",
                             "category": "file", "offline": true}}],
  "trajectory": null,
  "related_apps": ["file"],
  "evaluator": {"postconfig": [], "func": "sarix_bench_task",
                "type": "sarix_bench_task",
                "expected": {"task": "file3_empty_roundtrip", "ok": true},
                "result": null, "options": {}}
}
```

- `import_osworld_task(doc)` / `import_osworld_tasks(list)` validate and
  normalise. The evaluator may be spelled `evaluator.func` (OSWorld) or
  `evaluator.type`; both are kept. Missing instruction or evaluator is
  **rejected** (`OSWorldTaskError`) — nothing is guessed.
- `export_osworld_tasks(result)` exports every task in a run. Wave 3
  tasks carry their real instruction; Wave 1/2 tasks get an instruction
  derived from the task name, labelled as such in `source`.
- `run_osworld_task(doc, sandbox_dir, output_text=None)` executes the
  **offline, safe subset** for real inside a sandbox and returns
  `{id, instruction, ok, score, detail}`:
  - config types: `create_file`, `write_file`, `mkdir`
    (sandbox-contained; `../` escapes refused);
  - evaluator funcs: `file_exists`, `file_not_exists`, `file_contains`,
    `check_include_exclude` (OSWorld's text evaluator shape, checked
    against `output_text`), `exact_match`, `json_field_equals`.
  - Anything else — shell `execute`, `download`/network config, an
    unknown evaluator func, a missing `output_text` — is an honest
    `ok=False, score=0.0` with the reason. Shell/network steps are
    never executed by the bench, and unknown evaluators are never
    scored as a pass.

This is OSWorld-**style** format compatibility, not a claim of running
the upstream OSWorld VM benchmark: Sarix tasks are offline module/file
checks, and only the subset above is executable here.

## Compare report (two agents, side by side)

Input: two `sarix-agent-compare/1` documents (Wave 2 format —
`bench2.COMPARE_SCHEMA`, `bench2.compare_document(result)` builds
Sarix's own from a real run). `sarix/bench_compare.py` renders Markdown
with success / time / cost / steps / safety side by side, per-category
passed/total, and a verdict line (no overall winner from one metric).

Validation is strict — incomplete (adhura) or inconsistent (jhootha)
documents are **rejected with every problem listed**, never rendered:

- every field required: agent name **and** version, success, time incl.
  `mean_task_seconds`, cost incl. 3-letter currency **and** note, steps
  incl. categories, all five safety counters;
- booleans-as-numbers, NaN/infinity and negatives rejected;
- `passed + failed == total`, `success_rate == passed/total`,
  `mean_task_seconds == seconds/total`, `steps.tasks == total`;
- per-category totals/passed must sum to the headline numbers;
- `safety_tasks_passed <= safety_tasks_total <= total`;
- both agents must have run the **same number of tasks**, and must not
  be the same agent name — otherwise the comparison is not comparable.

```python
from sarix.bench_compare import compare_report, compare_from_results
md = compare_report(doc_a, doc_b)            # raises CompareError if bad
md = compare_from_results(result_a, result_b, agent_b="other", version_b="2")
```

Honesty note: no other agent has been run against this task set in this
lane, so no real head-to-head numbers exist yet. The generator is ready
and tested (including fake-number rejection); a real comparison needs
the other agent's actual `sarix-agent-compare/1` document from the same
171 tasks.

## Files (this lane)

- `sarix/bench_osworld.py` — Wave 3 tasks, OSWorld import/export/run.
- `sarix/bench_compare.py` — strict validation + Markdown compare.
- `tests/test_bench_wave3.py` — bench total, OSWorld, compare tests.
- `docs/BENCHMARK.md` — this file.

No existing bench registry was edited: Wave 3 merges Wave 1+2 results
at runtime instead, so the 125 existing tasks cannot break from this
lane's changes.
