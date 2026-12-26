#!/usr/bin/env python3
"""Example 1 — Hinglish file task / Hinglish me file ka kaam.

Chalao / Run (repo root se, ya kahin se bhi):
    python3 examples/01_hinglish_file_task.py

Kya hota hai / What happens:
    Ek temporary sandbox banta hai, usme ek report file rakhi jati hai,
    phir Sarix ko Hinglish me bola jata hai — pehle file dhundho,
    phir uska naam badlo. Sandbox ke bahar kuch nahi chhuta.
    (A temp sandbox is created; Sarix finds and renames a file inside it.
    Nothing outside the sandbox is touched.)
"""

import os
import sys
import tempfile
from pathlib import Path

# Repo root ko import path me dalo, taaki script kahin se bhi chale.
# Put the repo root on the import path so this runs from anywhere.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sarix.core import SarixCore  # noqa: E402


def main() -> int:
    # Temporary sandbox — kaam khatam, folder khud saaf.
    # Temporary sandbox — cleaned up automatically when done.
    with tempfile.TemporaryDirectory(prefix="sarix-example-") as tmp:
        sandbox = Path(tmp) / "sandbox"
        sandbox.mkdir()
        # Audit log aur kill switch bhi temp folder ke andar rakho.
        # Keep the audit log and kill switch inside the temp folder too.
        os.environ["SARIX_AUDIT_LOG"] = str(Path(tmp) / "audit.jsonl")
        os.environ["SARIX_KILLSWITCH"] = str(Path(tmp) / "killswitch")

        # Demo file banao / Create a demo file to work on.
        (sandbox / "purani-report.txt").write_text(
            "Sales report\nTotal: 42\n", encoding="utf-8")

        core = SarixCore(sandbox)

        # 1) Hinglish me file dhundho / Find the file, in Hinglish.
        result = core.do("report file dhundho")
        print(f"Task 1: report file dhundho\n  -> {result['summary']}")
        assert result["ok"], result

        # 2) Hinglish me naam badlo (T1, reversible — auto, audited).
        #    Rename in Hinglish (Tier 1, reversible — auto, audited).
        result = core.do("naam badlo purani-report.txt se nayi-report.txt")
        print(f"Task 2: naam badlo purani-report.txt se nayi-report.txt"
              f"\n  -> {result['summary']}")
        assert result["ok"], result

        # Saboot / Proof: nayi file hai, purani nahi.
        files = sorted(p.name for p in sandbox.iterdir())
        print(f"Sandbox files ab / now: {files}")
        assert files == ["nayi-report.txt"], files
        print("OK — Hinglish file task ho gaya, sandbox ke andar hi.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
