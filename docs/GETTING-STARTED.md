# Getting Started with Sarix

**OpenSarix — Rule Every Screen.**

Sarix is a Sovereign Screen Operator you run from your own machine. You
state the task in Hindi, Hinglish, or English; Sarix plans it, checks
every step against a deterministic safety policy, executes inside a
sandbox, verifies the result, and records a hash-chained audit log.

## Requirements

- **Python 3.12 or newer.** That is the whole list.
- **Zero dependencies.** Sarix is standard-library only — no
  `pip install`, no supply-chain roulette. If Python 3.12 runs, Sarix
  runs.
- Optional: a model API key (bring your own). Everything works offline
  without one; see [Model keys](#optional-model-keys-byok) below.
- Optional: `tesseract` for OCR. Without it, Sarix says so plainly
  instead of inventing text — see [OCR](OCR.md).

## Install

```bash
git clone https://github.com/hexray1/opensarix.git
cd opensarix
python3 -m sarix.cli --help
```

There is no build step and nothing to compile.

## Your first task: dry-run

Always look before you leap. `--dry-run` prints the exact plan and the
policy decision for every step, and changes nothing:

```bash
python3 -m sarix.cli do "report file dhundho" --dry-run
```

```text
🟢 Sarix — task: report file dhundho
   Sandbox: .../opensarix/sandbox
   Intent: file_find (confidence 0.95)
   Plan:
     1. [file_find] Sandbox me 'report' dhundho
✅ Dry-run: plan taiyaar hai, kuch execute nahi kiya (1 step)
```

Drop `--dry-run` to actually run it:

```bash
python3 -m sarix.cli do "report file dhundho"
```

## The sandbox

File actions are confined to a sandbox directory — by default
`sandbox/` in the repo, or `$SARIX_SANDBOX`, or `--sandbox PATH`:

```bash
python3 -m sarix.cli do "report file dhundho" --sandbox ~/my-sandbox
```

Paths that resolve outside the sandbox (absolute paths, `../` escapes,
symlinks pointing out) are rejected. Delete never means real delete:
files move to a trash folder, and only after your approval
(see [Safety](SAFETY.md)).

## Commands worth knowing

```bash
# Rename a file (reversible, Tier T1 — auto, always audited)
python3 -m sarix.cli do "naam badlo old.txt se new.txt"

# Extract data from a web page (read-only, Tier T0)
python3 -m sarix.cli do "website se data nikalo https://example.com"

# Draft a mail — draft only. Sending is Tier T2 and always needs
# your explicit approval of the exact recipient and final text.
python3 -m sarix.cli do "mail draft karo team@example.com ko"

# Stop everything, right now (kill switch)
python3 -m sarix.cli do "ruk"

# List the 8 bundled skills
python3 -m sarix.cli skill list

# Run the 171-task offline benchmark
python3 -m sarix.bench_osworld

# Serve Sarix as an MCP server for other agents (stdio JSON-RPC 2.0)
python3 -m sarix.cli mcp serve
```

`--yes` auto-approves approval-tier steps for that invocation only.
Use it deliberately; it is never the default.

## Optional model keys (BYOK)

Sarix routes prompts to the first configured provider and falls back to
a deterministic offline rule engine when no key is present:

```bash
export NVIDIA_API_KEY="..."      # or GEMINI_API_KEY / OPENAI_API_KEY
export OPENROUTER_API_KEY="..."  # or OLLAMA_HOST for a local model
```

Keys are read from the environment and are never printed or logged.
Never commit keys to a repository. To verify a key with one tiny real
call, see [Model Live](MODEL-LIVE.md).

## Verify your install

```bash
# Benchmark: 171 offline tasks, no network, no model spend
python3 -m sarix.bench_osworld

# Full test suite
python3 -m unittest discover -s tests
```

Measured on the build machine (26 Dec 2026, Linux, Python 3.12):
benchmark **171/171 passed** in about a second; test suite **772 tests
run, 771 passed, 1 skipped** (the skip is an environment-gated live
voice round-trip). Your numbers should match on pass counts; wall-clock
will vary. Details and honest limits: [Benchmark](BENCHMARK.md).

## Next steps

- [Architecture](ARCHITECTURE.md) — how the 7 layers fit together
- [Safety](SAFETY.md) — the approval tiers that guard every action
- [Skills](SKILLS.md) — what the bundled playbooks can do
