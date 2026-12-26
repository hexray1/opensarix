"""Sarix MCP server — stdio JSON-RPC 2.0 (Python 3.12 stdlib only).

Transport: newline-delimited JSON on stdin/stdout (the MCP stdio
transport). One JSON-RPC request per line, one response per line;
notifications get no response.

Methods:
    initialize               -> protocolVersion, capabilities, serverInfo
    notifications/initialized-> None (notification, no reply)
    tools/list               -> the 4 Sarix tools with input schemas
    tools/call               -> run one tool, MCP content result
    ping                     -> {}
    anything else            -> JSON-RPC error -32601 (method not found)

Tools:
    sarix_do            {task, dry_run?}   run a task through SarixCore
    sarix_policy_check  {kind, ...}        PolicyEngine decision for an action
    sarix_audit_verify  {}                 AuditLog hash-chain verification
    sarix_stop          {}                 trip the file-based kill switch

Core/policy/audit/killswitch are imported lazily behind a guard: if a
module is missing or fails to import, the tool returns an honest
``isError`` result naming the failure instead of crashing the server.

Paths (environment overrides, else under the sandbox dir):
    SARIX_SANDBOX     sandbox dir          (default: ./sandbox)
    SARIX_AUDIT_LOG   audit log path       (default: <sandbox>/audit.jsonl)
    SARIX_KILLSWITCH  kill switch path     (default: <sandbox>/.sarix-killswitch)
"""

from __future__ import annotations

import importlib
import json
import os
import sys
from pathlib import Path

__all__ = ["handle", "serve", "TOOLS", "SERVER_NAME", "SERVER_VERSION"]

SERVER_NAME = "Sarix"
SERVER_VERSION = "0.1.0"
_DEFAULT_PROTOCOL_VERSION = "2024-11-05"

# JSON-RPC 2.0 error codes used here.
_PARSE_ERROR = -32700
_INVALID_REQUEST = -32600
_METHOD_NOT_FOUND = -32601
_INVALID_PARAMS = -32602

TOOLS: list[dict] = [
    {
        "name": "sarix_do",
        "description": (
            "Run a task through Sarix (plan, policy-check, execute, verify). "
            "Set dry_run=true to plan without executing anything."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "task": {
                    "type": "string",
                    "description": "The task, e.g. 'report file dhundho'.",
                },
                "dry_run": {
                    "type": "boolean",
                    "description": "Plan only, execute nothing. Default false.",
                    "default": False,
                },
            },
            "required": ["task"],
            "additionalProperties": False,
        },
    },
    {
        "name": "sarix_policy_check",
        "description": (
            "Ask the Sarix policy engine whether an action kind is allowed, "
            "which tier (T0-T5) it falls in, and whether it needs approval. "
            "Pay (T4) always needs approval and is never auto-allowed."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "description": (
                        "Action kind: file_find, file_rename, file_read, "
                        "file_write, file_list, file_delete, web_fetch, "
                        "web_extract, mail_draft, mail_send, pay, stop, noop."
                    ),
                },
                "params": {
                    "type": "object",
                    "description": "Optional action params.",
                    "default": {},
                },
                "description": {
                    "type": "string",
                    "description": "Optional human description of the action.",
                    "default": "",
                },
            },
            "required": ["kind"],
            "additionalProperties": False,
        },
    },
    {
        "name": "sarix_audit_verify",
        "description": "Verify the Sarix audit log hash chain (ok, count, broken_at).",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "sarix_stop",
        "description": (
            "Trip the Sarix kill switch so running/future work stops "
            "(file-based, so other processes see it too)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
]

_TOOL_NAMES = {tool["name"] for tool in TOOLS}


# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------

def _sandbox_dir() -> Path:
    return Path(os.environ.get("SARIX_SANDBOX") or Path.cwd() / "sandbox")


def _audit_path() -> Path:
    env = os.environ.get("SARIX_AUDIT_LOG")
    return Path(env) if env else _sandbox_dir() / "audit.jsonl"


def _killswitch_path() -> Path:
    env = os.environ.get("SARIX_KILLSWITCH")
    return Path(env) if env else _sandbox_dir() / ".sarix-killswitch"


# --------------------------------------------------------------------------
# Guarded lazy imports of sibling lanes
# --------------------------------------------------------------------------

def _load(module_name: str, attr: str):
    """Import ``attr`` from sibling module ``sarix.<module_name>``.

    Raises the real ImportError/AttributeError if unavailable — callers
    turn that into an honest error result, never a crash.
    """
    errors: list[Exception] = []
    candidates: list[tuple[str, str | None]] = []
    if __package__:
        candidates.append((f".{module_name}", __package__))
    candidates.append((f"sarix.{module_name}", None))
    for name, package in candidates:
        try:
            module = importlib.import_module(name, package)
            return getattr(module, attr)
        except Exception as exc:  # missing module or broken import inside it
            errors.append(exc)
    raise errors[-1]


# --------------------------------------------------------------------------
# Tool implementations — each returns a JSON-serialisable payload dict.
# Failures raise; _call_tool converts them to isError results.
# --------------------------------------------------------------------------

def _tool_do(arguments: dict) -> dict:
    task = arguments.get("task")
    if not isinstance(task, str) or not task.strip():
        raise _InvalidParams("sarix_do requires a non-empty string 'task'")
    dry_run = bool(arguments.get("dry_run", False))
    core_cls = _load("core", "SarixCore")
    sandbox = _sandbox_dir()
    sandbox.mkdir(parents=True, exist_ok=True)
    core = core_cls(str(sandbox), dry_run=dry_run)
    result = core.do(task)
    if not isinstance(result, dict):
        return {"ok": False, "error": f"SarixCore.do returned {type(result).__name__}, expected dict"}
    return result


def _tool_policy_check(arguments: dict) -> dict:
    kind = arguments.get("kind")
    if not isinstance(kind, str) or not kind.strip():
        raise _InvalidParams("sarix_policy_check requires a non-empty string 'kind'")
    params = arguments.get("params") or {}
    if not isinstance(params, dict):
        raise _InvalidParams("sarix_policy_check 'params' must be an object")
    description = arguments.get("description") or ""
    policy_cls = _load("policy", "PolicyEngine")
    action = {"kind": kind, "params": params, "description": str(description)}
    decision = policy_cls().decide(action)
    if not isinstance(decision, dict):
        return {"ok": False, "error": f"PolicyEngine.decide returned {type(decision).__name__}, expected dict"}
    return {"ok": True, "kind": kind, **decision}


def _tool_audit_verify(arguments: dict) -> dict:
    audit_cls = _load("audit", "AuditLog")
    path = _audit_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    result = audit_cls(str(path)).verify()
    if not isinstance(result, dict):
        return {"ok": False, "error": f"AuditLog.verify returned {type(result).__name__}, expected dict"}
    return result


def _tool_stop(arguments: dict) -> dict:
    killswitch_cls = _load("killswitch", "KillSwitch")
    path = _killswitch_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    switch = killswitch_cls(str(path))
    switch.trip()
    tripped = switch.tripped() if hasattr(switch, "tripped") else True
    return {"ok": True, "stopped": True, "tripped": bool(tripped)}


_TOOL_FUNCS = {
    "sarix_do": _tool_do,
    "sarix_policy_check": _tool_policy_check,
    "sarix_audit_verify": _tool_audit_verify,
    "sarix_stop": _tool_stop,
}


class _InvalidParams(Exception):
    """Bad tool arguments -> JSON-RPC -32602."""


# --------------------------------------------------------------------------
# JSON-RPC plumbing
# --------------------------------------------------------------------------

def _result(request_id, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": request_id,
            "error": {"code": code, "message": message}}


def _tool_result(payload: dict, is_error: bool) -> dict:
    return {
        "content": [
            {"type": "text",
             "text": json.dumps(payload, ensure_ascii=False, default=str)}
        ],
        "structuredContent": payload,
        "isError": is_error,
    }


def _call_tool(request_id, params) -> dict:
    if not isinstance(params, dict):
        return _error(request_id, _INVALID_PARAMS,
                      "tools/call params must be an object {name, arguments}")
    name = params.get("name")
    arguments = params.get("arguments") or {}
    if name not in _TOOL_NAMES:
        return _error(request_id, _INVALID_PARAMS, f"unknown tool: {name!r}")
    if not isinstance(arguments, dict):
        return _error(request_id, _INVALID_PARAMS,
                      "tools/call 'arguments' must be an object")
    try:
        payload = _TOOL_FUNCS[name](arguments)
    except _InvalidParams as exc:
        return _error(request_id, _INVALID_PARAMS, str(exc))
    except Exception as exc:
        # Missing sibling module, or the tool itself failed: honest error
        # result, server stays alive.
        payload = {
            "ok": False,
            "tool": name,
            "error": f"{type(exc).__name__}: {exc}",
        }
        return _result(request_id, _tool_result(payload, is_error=True))
    is_error = payload.get("ok") is False
    return _result(request_id, _tool_result(payload, is_error=is_error))


def handle(request: dict) -> dict | None:
    """Handle one JSON-RPC request dict; return the response dict or None.

    None is returned for notifications (``notifications/*``), which by
    JSON-RPC/MCP rules get no reply. Kept separate from serve() so tests
    (and other lanes) can call it directly without stdio.
    """
    if not isinstance(request, dict):
        return _error(None, _INVALID_REQUEST, "request must be a JSON object")
    method = request.get("method")
    request_id = request.get("id")
    if not isinstance(method, str) or not method:
        return _error(request_id, _INVALID_REQUEST, "request 'method' must be a string")

    if method.startswith("notifications/"):
        return None

    params = request.get("params") or {}

    if method == "initialize":
        client_version = params.get("protocolVersion") if isinstance(params, dict) else None
        return _result(request_id, {
            "protocolVersion": client_version or _DEFAULT_PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        })
    if method == "ping":
        return _result(request_id, {})
    if method == "tools/list":
        return _result(request_id, {"tools": TOOLS})
    if method == "tools/call":
        return _call_tool(request_id, params)
    return _error(request_id, _METHOD_NOT_FOUND, f"method not found: {method}")


def serve(stdin=None, stdout=None) -> int:
    """stdio loop: read newline-delimited JSON-RPC, write responses.

    Returns 0 on EOF. Blank lines are skipped; a line that is not valid
    JSON gets a -32700 parse error and the loop continues.
    """
    stdin = stdin if stdin is not None else sys.stdin
    stdout = stdout if stdout is not None else sys.stdout
    try:
        for line in stdin:
            line = line.strip()
            if not line:
                continue
            try:
                request = json.loads(line)
            except json.JSONDecodeError as exc:
                response = _error(None, _PARSE_ERROR, f"parse error: {exc}")
            else:
                response = handle(request)
            if response is None:
                continue
            stdout.write(json.dumps(response, ensure_ascii=False, default=str) + "\n")
            stdout.flush()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(serve())
