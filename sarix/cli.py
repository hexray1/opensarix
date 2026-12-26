"""Sarix CLI — python3 -m sarix.cli

Commands:
  do "<task>" [--dry-run] [--yes] [--sandbox PATH]
  bench run [--sandbox PATH]
  skill list
  mcp serve
  --help

--yes ka matlab: approval wale step auto-approve (sirf is flag par).
Bina --yes ke, terminal ho to poochha jaata hai; terminal na ho to step
approval-pending par ruk jaata hai — chupke se approve kabhi nahi.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

HELP = """Sarix — Sovereign Screen Operator (Wave 1)
Naam spelling: Sarix. Local-first, approval-gated, sachha report.

Usage:
  python3 -m sarix.cli do "<task>" [--dry-run] [--yes] [--sandbox PATH]
  python3 -m sarix.cli bench run [--sandbox PATH]
  python3 -m sarix.cli skill list
  python3 -m sarix.cli mcp serve
  python3 -m sarix.cli --help

Examples:
  python3 -m sarix.cli do "report file dhundho"
  python3 -m sarix.cli do "naam badlo purana.txt se naya.txt" --dry-run
  python3 -m sarix.cli do "mail draft karo dost@example.com ko subject: Hello"
  python3 -m sarix.cli do "ruk jao"

Flags:
  --dry-run   Plan dikhao, execute mat karo (kuch nahi badlega)
  --yes       Approval wale step auto-approve (sirf is flag par)
  --sandbox   Sandbox folder (default: repo ka sandbox/ ya $SARIX_SANDBOX)

Safety: mail bhejna / delete / payment approval ke bina kabhi nahi.
Draft banta hai, bhejta nahi — send alag action hai.
"""


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _default_sandbox() -> Path:
    env = os.environ.get("SARIX_SANDBOX")
    if env:
        return Path(env).expanduser()
    return _repo_root() / "sandbox"


def _parse_flags(args: list[str]) -> tuple[list[str], dict]:
    """Positional words aur flags alag karo. Unknown flag = error marker."""
    positional: list[str] = []
    flags = {"dry_run": False, "yes": False, "sandbox": None, "unknown": []}
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--dry-run":
            flags["dry_run"] = True
        elif arg == "--yes":
            flags["yes"] = True
        elif arg == "--sandbox" and i + 1 < len(args):
            i += 1
            flags["sandbox"] = args[i]
        elif arg.startswith("--sandbox="):
            flags["sandbox"] = arg.split("=", 1)[1]
        elif arg.startswith("-"):
            flags["unknown"].append(arg)
        else:
            positional.append(arg)
        i += 1
    return positional, flags


def _approve_interactive(action: dict) -> bool:
    print(f"\n⚠️  Approval chahiye: {action.get('description', action.get('kind'))}")
    try:
        answer = input("Approve karein? [y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    return answer in {"y", "yes", "haan", "ha"}


def _cmd_do(args: list[str]) -> int:
    positional, flags = _parse_flags(args)
    if flags["unknown"]:
        print(f"Samajh nahi aaya flag: {', '.join(flags['unknown'])}")
        print("Madad ke liye: python3 -m sarix.cli --help")
        return 2
    task = " ".join(positional).strip()
    if not task:
        print('Task to do: python3 -m sarix.cli do "report file dhundho"')
        return 2

    from sarix.core import SarixCore

    sandbox = Path(flags["sandbox"]).expanduser() if flags["sandbox"] \
        else _default_sandbox()
    if flags["yes"]:
        approve_fn = lambda action: True  # noqa: E731 — sirf --yes par
    elif sys.stdin.isatty():
        approve_fn = _approve_interactive
    else:
        approve_fn = None  # approval pending par rukega, auto nahi

    core = SarixCore(sandbox, approve_fn=approve_fn,
                     dry_run=flags["dry_run"])
    print(f"🟢 Sarix — task: {task}")
    print(f"   Sandbox: {sandbox}")
    started = time.perf_counter()
    result = core.do(task)
    elapsed = time.perf_counter() - started

    intent = result.get("intent") or {}
    print(f"   Intent: {intent.get('intent', '?')} "
          f"(confidence {intent.get('confidence', 0):.2f})")
    plan = result.get("plan") or []
    if plan:
        print("   Plan:")
        for i, action in enumerate(plan, 1):
            print(f"     {i}. [{action['kind']}] {action['description']}")
    for step in result.get("steps") or []:
        mark = "✅" if step["ok"] else "❌"
        print(f"   {mark} {step['action']['description']}")
        if step.get("output"):
            for line in str(step["output"]).splitlines()[:20]:
                print(f"      {line}")
        if step.get("error"):
            print(f"      Error: {step['error']}")
    print(f"{'✅' if result['ok'] else '❌'} {result['summary']}")
    print(f"⏱  {elapsed:.2f}s (core {result.get('seconds', 0):.2f}s)")
    return 0 if result["ok"] else 1


def _cmd_bench(args: list[str]) -> int:
    positional, flags = _parse_flags(args)
    if positional and positional[0] != "run":
        print("Usage: python3 -m sarix.cli bench run [--sandbox PATH]")
        return 2
    try:
        from sarix import bench as bench_mod
    except Exception:
        print("❌ Bench module abhi nahi mila (sarix/bench.py) — "
              "jhootha result nahi dunga.")
        return 1
    sandbox = Path(flags["sandbox"]).expanduser() if flags["sandbox"] \
        else _default_sandbox()
    started = time.perf_counter()
    try:
        report = bench_mod.run_bench(sandbox_dir=str(sandbox))
    except TypeError:
        report = bench_mod.run_bench()
    elapsed = time.perf_counter() - started
    if not isinstance(report, dict):
        print(f"❌ Bench ne ajeeb result diya: {report!r}")
        return 1
    print(f"🧪 Sarix bench: {report.get('passed', 0)}/"
          f"{report.get('total', 0)} pass, {report.get('failed', 0)} fail")
    for item in report.get("results") or []:
        mark = "✅" if item.get("ok") else "❌"
        print(f"   {mark} {item.get('name', '?')} "
              f"({item.get('seconds', 0):.2f}s) {item.get('detail', '')}")
    print(f"⏱  {elapsed:.2f}s")
    return 0 if report.get("failed", 1) == 0 else 1


def _cmd_skill(args: list[str]) -> int:
    positional, _flags = _parse_flags(args)
    if positional and positional[0] != "list":
        print("Usage: python3 -m sarix.cli skill list")
        return 2
    seen: dict[str, Path] = {}
    for base in (_repo_root() / "skills", Path.cwd() / "skills"):
        if base.is_dir():
            for skill_file in sorted(base.rglob("SKILL.md")):
                seen.setdefault(skill_file.parent.name, skill_file)
    if not seen:
        print("Koi skill nahi mili (skills/*/SKILL.md khaali hai) — "
              "sach yahi hai.")
        return 0
    print(f"🧩 Sarix skills ({len(seen)}):")
    for name in sorted(seen):
        title = ""
        try:
            for line in seen[name].read_text(
                    encoding="utf-8", errors="ignore").splitlines():
                if line.strip().startswith("#"):
                    title = line.strip().lstrip("#").strip()
                    break
        except OSError:
            pass
        print(f"   - {name}" + (f" — {title}" if title else ""))
    return 0


def _cmd_mcp(args: list[str]) -> int:
    positional, _flags = _parse_flags(args)
    if positional and positional[0] != "serve":
        print("Usage: python3 -m sarix.cli mcp serve")
        return 2
    try:
        from sarix import mcp_server
    except Exception:
        print("❌ MCP server module abhi nahi mila (sarix/mcp_server.py) — "
              "jhootha serve nahi karunga.")
        return 1
    print("🟢 Sarix MCP server shuru (stdio JSON-RPC)…", file=sys.stderr)
    for name in ("main", "serve", "run"):
        fn = getattr(mcp_server, name, None)
        if callable(fn):
            result = fn()
            return int(result) if isinstance(result, int) else 0
    print("❌ sarix/mcp_server.py me main/serve/run koi entry nahi mili.")
    return 1


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in {"--help", "-h", "help"}:
        print(HELP)
        return 0
    command, rest = args[0], args[1:]
    if rest and rest[0] in {"--help", "-h"}:
        print(HELP)
        return 0
    if command == "do":
        return _cmd_do(rest)
    if command == "bench":
        return _cmd_bench(rest)
    if command == "skill":
        return _cmd_skill(rest)
    if command == "mcp":
        return _cmd_mcp(rest)
    print(f"❌ Samajh nahi aaya command: {command}")
    print(HELP)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
