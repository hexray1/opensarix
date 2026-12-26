#!/usr/bin/env python3
"""Example 5 — Benchmark + skill istemal / Benchmark and a bundled skill.

Chalao / Run:
    python3 examples/05_benchmark_and_skill.py

Do cheezein / Two things:
    1) Offline benchmark chalao aur sachha score dekho (fail chhupaya
       nahi jata). / Run the offline benchmark; failures are reported,
       never hidden.
    2) Ek bundled skill ka asli implementation use karo — CSV likho/
       padho (excel-xlsx skill) aur GST split nikalo (tally-gst skill).
       Sab sandbox ke andar. / Use real skill implementations — CSV
       write/read and a GST split — all inside the sandbox.
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sarix.bench import run_bench  # noqa: E402
from sarix.skills_impl import compute_gst, read_csv, write_csv  # noqa: E402


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="sarix-example-") as tmp:
        sandbox = Path(tmp) / "sandbox"
        sandbox.mkdir()

        # 1) Benchmark — apna alag subfolder banata aur saaf karta hai.
        #    Benchmark — makes and cleans its own subfolder.
        report = run_bench(sandbox_dir=str(sandbox))
        print(f"Benchmark: {report['passed']}/{report['total']} pass, "
              f"{report['failed']} fail, {report['seconds']}s")
        for entry in report["results"]:
            if not entry["ok"]:  # fail ho to naam ke saath dikhao
                print(f"  FAIL {entry['name']}: {entry['detail']}")
        assert report["failed"] == 0, report

        # 2) Skill: CSV banao, wapas padho, total nikalo.
        #    Skill: write a CSV, read it back, total it.
        written = write_csv(
            "sales.csv",
            [["item", "amount"], ["chai", 120], ["biscuit", 80]],
            sandbox_dir=sandbox)
        rows = read_csv("sales.csv", sandbox_dir=sandbox)
        total = sum(int(row[1]) for row in rows[1:])
        print(f"CSV skill: {written['rows']} rows likhi, wapas padhi {rows}, "
              f"total = Rs {total}")
        assert total == 200

        # 3) Skill: GST split (intra-state = CGST + SGST aadha-aadha).
        gst = compute_gst(1000, 18, intra_state=True)
        print(f"GST skill: Rs 1000 par 18% -> CGST Rs {gst['cgst']}, "
              f"SGST Rs {gst['sgst']}, kul / grand total Rs {gst['grand_total']}")
        assert gst["cgst"] == gst["sgst"] == 90.0
        assert gst["grand_total"] == 1180.0

        print("OK — benchmark pass, skills asli kaam kar rahi hain.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
