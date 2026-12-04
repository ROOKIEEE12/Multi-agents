#!/usr/bin/env python3
"""
Dev Agent Security Firewall MCP Server (Zero-Dependency Stdio JSON-RPC 2.0)

Exposes deterministic verification tools to keep single-loop & isolated subagent
workflows secure, supply-chain verified, and monotonically safe:
  - verify_packages_supply_chain: Live PyPI/npm + OSV.dev CVE & slopsquatting check
  - run_security_oracle:          Python AST + JS/TS + secrets + optional SAST scanners
  - check_monotonicity_snapshot:  SCAFFOLD-CEGIS safety & test regression gate
  - check_business_logic_surface: High-risk auth/payment/ledger/migration escalator
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))
import firewall_core as fc  # noqa: E402


def _configure_stdio() -> None:
    if hasattr(sys.stdin, "buffer"):
        sys.stdin = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", newline="\n", write_through=True)
    if hasattr(sys.stderr, "buffer"):
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", newline="\n", write_through=True)


TOOLS: list[dict[str, Any]] = [
    {
        "name": "verify_packages_supply_chain",
        "description": (
            "Verify Python (pypi) or JS/TS (npm) packages against live registries and OSV.dev CVEs "
            "before installation to prevent AI slopsquatting (19.7% hallucination class) and vulnerable dependencies."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "packages": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "List of package names or requirement specs to verify",
                },
                "ecosystem": {
                    "type": "string",
                    "enum": ["pypi", "npm"],
                    "default": "pypi",
                    "description": "Target package ecosystem",
                },
            },
            "required": ["packages"],
        },
    },
    {
        "name": "run_security_oracle",
        "description": (
            "Run deterministic multi-layer security scanning (Python AST taint/sink analysis, JS/TS security rules, "
            "secret detection, tracked .env check, plus optional bandit/semgrep) on a repository or git diff."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo_path": {"type": "string", "description": "Absolute or relative repository path"},
                "diff_only": {"type": "boolean", "default": False, "description": "Only scan git modified/untracked files"},
                "base_ref": {"type": "string", "default": "HEAD", "description": "Git reference for diff_only"},
                "include_external": {"type": "boolean", "default": True, "description": "Run bandit/semgrep if installed"},
            },
            "required": ["repo_path"],
        },
    },
    {
        "name": "check_monotonicity_snapshot",
        "description": (
            "Enforce SCAFFOLD-CEGIS safety & test monotonicity across iterative fixes: records best verified baseline "
            "and rejects candidate patches that reduce passing tests or introduce new security findings."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo_path": {"type": "string"},
                "action": {"type": "string", "enum": ["record", "verify"]},
                "tests_passed": {"type": "integer"},
                "tests_failed": {"type": "integer"},
                "security_findings": {"type": "integer"},
                "critical_findings": {"type": "integer"},
                "label": {"type": "string", "default": ""},
            },
            "required": [
                "repo_path",
                "action",
                "tests_passed",
                "tests_failed",
                "security_findings",
                "critical_findings",
            ],
        },
    },
    {
        "name": "check_business_logic_surface",
        "description": (
            "Detect high-risk auth, payment/ledger, migration, SSRF/upload, or smart-contract surfaces in changed files "
            "to determine whether Gate 3 Red-Team & LogicScan Invariant auditing is mandatory."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo_path": {"type": "string"},
                "base_ref": {"type": "string", "default": "HEAD"},
            },
            "required": ["repo_path"],
        },
    },
]

TOOL_DISPATCH = {
    "verify_packages_supply_chain": fc.verify_packages_supply_chain,
    "run_security_oracle": fc.run_security_oracle,
    "check_monotonicity_snapshot": fc.check_monotonicity_snapshot,
    "check_business_logic_surface": fc.check_business_logic_surface,
}


def _send(msg: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def handle_request(req: dict[str, Any]) -> dict[str, Any] | None:
    """Handle one JSON-RPC 2.0 MCP request."""
    req_id = req.get("id")
    method = req.get("method", "")
    params = req.get("params") or {}

    if req_id is None:
        return None

    if method == "initialize":
        client_proto = params.get("protocolVersion") or "2024-11-05"
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": client_proto,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "dev-agent-security", "version": "2.0.0"},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        tool_name = params.get("name", "")
        arguments = params.get("arguments") or {}
        fn = TOOL_DISPATCH.get(tool_name)
        if not fn:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Unknown tool: {tool_name}"},
            }
        try:
            output = fn(**arguments)
            is_err = isinstance(output, dict) and "error" in output and len(output) <= 4
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(output, indent=2, ensure_ascii=False)}],
                    "isError": bool(is_err),
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Tool execution error: {exc}"}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def main() -> None:
    _configure_stdio()
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError as exc:
            _send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}})
            continue
        resp = handle_request(msg)
        if resp is not None:
            _send(resp)


if __name__ == "__main__":
    main()
