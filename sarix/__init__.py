"""Sarix — open-source Sovereign Screen Operator.

Wave 1: sandboxed Linux file operator, read-only web extraction, Hinglish/
Hindi/English intent parsing, T0-T5 policy engine, hash-chained audit log,
kill switch, BYOK model router with offline fallback, local SQLite memory,
and an MCP server. Python 3.12 standard library only.

Safety promise: the model proposes actions; a separate deterministic policy
engine decides. Sending and deleting need user approval, paying is never
automatic, and reading secrets or deleting logs is blocked unconditionally.
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
