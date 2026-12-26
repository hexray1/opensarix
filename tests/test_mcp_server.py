"""Lane 10 tests: Sarix MCP server (stdio JSON-RPC 2.0).

Run from ~/workspace/sarix:  python3 -m unittest discover -s tests -v

Sibling lanes (core/policy/audit/killswitch) are imported by the server
behind a guard. Where a sibling is present these tests assert its real
behaviour strictly; where it is not yet present they assert the honest
isError result instead of a crash. Either way the server must not die.
"""

import io
import importlib
import json
import os
import tempfile
import unittest

from sarix.mcp_server import handle, serve


def rpc(method, params=None, request_id=1):
    request = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        request["params"] = params
    return handle(request)


def call_tool(name, arguments=None, request_id=1):
    return rpc("tools/call", {"name": name, "arguments": arguments or {}}, request_id)


def payload_of(response):
    """structuredContent of a tools/call response (must be a result)."""
    assert "result" in response, response
    return response["result"]["structuredContent"]


def sibling_available(module_name):
    try:
        importlib.import_module(f"sarix.{module_name}")
    except Exception:
        return False
    return True


class McpServerTest(unittest.TestCase):
    def setUp(self):
        # Keep any sandbox/audit/killswitch writes inside a temp dir.
        self._tmp = tempfile.TemporaryDirectory()
        self._old_env = {k: os.environ.get(k) for k in
                         ("SARIX_SANDBOX", "SARIX_AUDIT_LOG", "SARIX_KILLSWITCH")}
        os.environ["SARIX_SANDBOX"] = self._tmp.name
        os.environ.pop("SARIX_AUDIT_LOG", None)
        os.environ.pop("SARIX_KILLSWITCH", None)

    def tearDown(self):
        for key, value in self._old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()

    # -- protocol ------------------------------------------------------

    def test_initialize(self):
        response = rpc("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "0"},
        }, request_id=7)
        self.assertEqual(response["jsonrpc"], "2.0")
        self.assertEqual(response["id"], 7)
        result = response["result"]
        self.assertEqual(result["protocolVersion"], "2024-11-05")
        self.assertEqual(result["serverInfo"]["name"], "Sarix")
        self.assertEqual(result["serverInfo"]["version"], "0.1.0")
        self.assertIn("tools", result["capabilities"])

    def test_initialize_without_params_uses_default_protocol(self):
        result = rpc("initialize")["result"]
        self.assertTrue(result["protocolVersion"])
        self.assertEqual(result["serverInfo"]["name"], "Sarix")

    def test_notifications_initialized_returns_none(self):
        self.assertIsNone(handle({
            "jsonrpc": "2.0", "method": "notifications/initialized",
        }))

    def test_ping(self):
        response = rpc("ping", request_id="abc")
        self.assertEqual(response["id"], "abc")
        self.assertEqual(response["result"], {})

    def test_unknown_method_is_minus_32601(self):
        response = rpc("resources/list")
        self.assertNotIn("result", response)
        self.assertEqual(response["error"]["code"], -32601)

    def test_malformed_request_is_invalid_request(self):
        response = handle({"jsonrpc": "2.0", "id": 3})
        self.assertEqual(response["error"]["code"], -32600)

    # -- tools/list -----------------------------------------------------

    def test_tools_list_has_four_tools(self):
        tools = rpc("tools/list")["result"]["tools"]
        self.assertEqual(len(tools), 4)
        self.assertEqual(
            {t["name"] for t in tools},
            {"sarix_do", "sarix_policy_check", "sarix_audit_verify", "sarix_stop"},
        )
        for tool in tools:
            self.assertEqual(tool["inputSchema"]["type"], "object")
            self.assertTrue(tool["description"])

    def test_tool_schemas_match_contract(self):
        tools = {t["name"]: t for t in rpc("tools/list")["result"]["tools"]}
        do_schema = tools["sarix_do"]["inputSchema"]
        self.assertEqual(do_schema["required"], ["task"])
        self.assertIn("dry_run", do_schema["properties"])
        policy_schema = tools["sarix_policy_check"]["inputSchema"]
        self.assertEqual(policy_schema["required"], ["kind"])

    # -- tools/call -----------------------------------------------------

    def test_policy_check_pay_needs_approval(self):
        response = call_tool("sarix_policy_check", {"kind": "pay"})
        payload = payload_of(response)
        if sibling_available("policy"):
            # Contract: T4 pay is never auto — approval always required.
            self.assertFalse(response["result"]["isError"], payload)
            self.assertTrue(payload["needs_approval"], payload)
            self.assertEqual(payload.get("tier"), "T4", payload)
        else:
            # Policy lane absent: honest error result, no crash.
            self.assertTrue(response["result"]["isError"], payload)
            self.assertFalse(payload["ok"])
            self.assertIn("policy", payload["error"])

    def test_policy_check_missing_kind_is_invalid_params(self):
        response = call_tool("sarix_policy_check", {})
        self.assertEqual(response["error"]["code"], -32602)

    def test_do_dry_run_or_honest_error(self):
        response = call_tool("sarix_do", {"task": "report file dhundho",
                                          "dry_run": True})
        payload = payload_of(response)
        # Content text must be the same payload as JSON.
        text = response["result"]["content"][0]["text"]
        self.assertEqual(json.loads(text), payload)
        if sibling_available("core"):
            self.assertIn("ok", payload)
            self.assertIn("summary", payload)
        else:
            self.assertTrue(response["result"]["isError"], payload)
            self.assertFalse(payload["ok"])
            self.assertIn("core", payload["error"])

    def test_do_missing_task_is_invalid_params(self):
        response = call_tool("sarix_do", {"dry_run": True})
        self.assertEqual(response["error"]["code"], -32602)

    def test_audit_verify_or_honest_error(self):
        response = call_tool("sarix_audit_verify")
        payload = payload_of(response)
        if sibling_available("audit"):
            self.assertIn("ok", payload)
            self.assertIn("count", payload)
            self.assertIn("broken_at", payload)
        else:
            self.assertTrue(response["result"]["isError"], payload)
            self.assertIn("audit", payload["error"])

    def test_stop_or_honest_error(self):
        response = call_tool("sarix_stop")
        payload = payload_of(response)
        if sibling_available("killswitch"):
            self.assertFalse(response["result"]["isError"], payload)
            self.assertTrue(payload["ok"])
            self.assertTrue(payload["tripped"])
        else:
            self.assertTrue(response["result"]["isError"], payload)
            self.assertIn("killswitch", payload["error"])

    def test_unknown_tool_is_invalid_params(self):
        response = call_tool("sarix_nope")
        self.assertEqual(response["error"]["code"], -32602)

    # -- serve() stdio loop ---------------------------------------------

    def test_serve_loop_skips_notifications_and_blank_lines(self):
        stdin = io.StringIO("\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                        "params": {"protocolVersion": "2024-11-05"}}),
            "",
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
        ]) + "\n")
        stdout = io.StringIO()
        self.assertEqual(serve(stdin, stdout), 0)
        lines = [json.loads(line) for line in stdout.getvalue().splitlines()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["result"]["serverInfo"]["name"], "Sarix")
        self.assertEqual(lines[1], {"jsonrpc": "2.0", "id": 2, "result": {}})

    def test_serve_loop_parse_error_then_continues(self):
        stdin = io.StringIO(
            "yeh json nahi hai\n"
            + json.dumps({"jsonrpc": "2.0", "id": 9, "method": "ping"}) + "\n"
        )
        stdout = io.StringIO()
        self.assertEqual(serve(stdin, stdout), 0)
        lines = [json.loads(line) for line in stdout.getvalue().splitlines()]
        self.assertEqual(lines[0]["error"]["code"], -32700)
        self.assertIsNone(lines[0]["id"])
        self.assertEqual(lines[1]["id"], 9)


if __name__ == "__main__":
    unittest.main()
