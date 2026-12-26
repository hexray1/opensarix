#!/usr/bin/env python3
"""Example 4 — MCP server istemal / Using Sarix as an MCP server.

Chalao / Run:
    python3 examples/04_mcp_server.py

Yeh example Sarix ko ek alag process me MCP server ki tarah chalata hai
(stdio JSON-RPC 2.0, jaise koi dusra agent karega), phir initialize,
tools/list aur tools/call bhejta hai. Sandbox temporary hai; sarix_do
dry-run me hai, isliye kuch execute bhi nahi hota.
(This launches Sarix as an MCP server in a subprocess — stdio JSON-RPC,
the way another agent would — then sends initialize, tools/list and
tools/call. Temp sandbox; sarix_do runs dry, so nothing executes.)
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="sarix-example-") as tmp:
        sandbox = Path(tmp) / "sandbox"
        sandbox.mkdir()
        (sandbox / "report.txt").write_text("demo\n", encoding="utf-8")

        # Server ko sandbox env se batao / Point the server at our sandbox.
        env = {**os.environ,
               "SARIX_SANDBOX": str(sandbox),
               "SARIX_AUDIT_LOG": str(Path(tmp) / "audit.jsonl"),
               "SARIX_KILLSWITCH": str(Path(tmp) / "killswitch")}

        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2024-11-05"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "sarix_policy_check",
                        "arguments": {"kind": "mail_send"}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": {"name": "sarix_do",
                        "arguments": {"task": "report file dhundho",
                                      "dry_run": True}}},
        ]
        stdin = "\n".join(json.dumps(r) for r in requests) + "\n"

        proc = subprocess.run(
            [sys.executable, "-m", "sarix.cli", "mcp", "serve"],
            input=stdin, capture_output=True, text=True,
            cwd=REPO, env=env, timeout=30)
        assert proc.returncode == 0, proc.stderr

        # Har line ek JSON-RPC jawab / One JSON-RPC response per line.
        replies = {r["id"]: r["result"]
                   for r in map(json.loads, proc.stdout.splitlines())}
        print(f"Server: {replies[1]['serverInfo']} "
              f"protocol={replies[1]['protocolVersion']}")
        tools = [t["name"] for t in replies[2]["tools"]]
        print(f"Tools: {tools}")
        assert tools == ["sarix_do", "sarix_policy_check",
                         "sarix_audit_verify", "sarix_stop"], tools

        policy = replies[3]["structuredContent"]
        print(f"sarix_policy_check(mail_send): tier={policy['tier']} "
              f"allowed={policy['allowed']} "
              f"needs_approval={policy['needs_approval']}")
        assert policy["tier"] == "T2" and policy["needs_approval"]

        plan = replies[4]["structuredContent"]
        print(f"sarix_do dry-run: {plan['summary']}")
        assert plan["ok"] and plan["steps"] == []  # dry-run: kuch chala nahi

        print("OK — MCP server jawab de raha hai, dry-run me kuch execute nahi hua.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
