#!/usr/bin/env python3
"""Example 3 — Mail draft + approval gate / Draft banta hai, bhejta nahi.

Chalao / Run:
    python3 examples/03_mail_draft_approval_gate.py

Sarix ka usool / The Sarix rule:
    Draft banana Tier T1 hai (auto, reversible). Mail *bhejna* Tier T2
    hai — har baar insaan ki approval chahiye. Is example me approval
    di hi nahi jati, isliye send ruk jata hai. Koi asli mail nahi jata.
    (Drafting is T1/auto. Sending is T2 and always needs human approval.
    This example never approves, so the send is blocked. No real mail.)
"""

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sarix.core import SarixCore  # noqa: E402
from sarix.policy import PolicyEngine  # noqa: E402


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="sarix-example-") as tmp:
        sandbox = Path(tmp) / "sandbox"
        sandbox.mkdir()
        os.environ["SARIX_AUDIT_LOG"] = str(Path(tmp) / "audit.jsonl")
        os.environ["SARIX_KILLSWITCH"] = str(Path(tmp) / "killswitch")

        # approve_fn nahi diya = approval pending, send kabhi auto nahi.
        # No approve_fn = approval pending; sending is never automatic.
        core = SarixCore(sandbox)

        # 1) Draft banao (T1) — sandbox/drafts/ me .eml file banti hai.
        #    Make a draft (T1) — an .eml file appears in sandbox/drafts/.
        task = "mail draft karo dost@example.com ko Kal 10 baje meeting hai"
        result = core.do(task)
        print(f"Task: {task}\n  -> {result['summary']}")
        assert result["ok"], result
        draft = sandbox / result["steps"][0]["data"]["draft_path"]
        print(f"Draft file ({draft.name}):\n{draft.read_text(encoding='utf-8')}")
        assert result["steps"][0]["data"]["sent"] is False

        # 2) Bhejne ki koshish (T2) — approval ke bina rukega.
        #    Try to send (T2) — blocked without approval.
        result = core.do("mail bhejo dost@example.com ko")
        print(f"Task: mail bhejo dost@example.com ko\n  -> {result['summary']}")
        assert not result["ok"], result
        assert result["steps"][0]["data"]["approval_pending"] is True

        # 3) Policy se seedha poochho / Ask the policy engine directly.
        for kind in ("mail_draft", "mail_send", "pay"):
            d = PolicyEngine().decide(
                {"kind": kind, "params": {}, "description": ""})
            print(f"Policy {kind:11s} tier={d['tier']} "
                  f"allowed={d['allowed']} needs_approval={d['needs_approval']}")

        print("OK — draft ban gaya, mail bheja NAHI gaya. Gate kaam kar raha hai.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
