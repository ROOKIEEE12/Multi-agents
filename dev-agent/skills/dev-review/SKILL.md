---
name: dev-review
description: >-
  Use this skill to perform a thorough Senior-Engineer code review, PR audit,
  security check, or pre-merge inspection on a git diff or codebase. Triggers
  on "review", "code review", "PR review", "check my diff", "security audit",
  "pre-merge", or "review changes".
---

# Code Review & Security Audit (Gate 3)

Perform an evidence-based, multi-pass review of changes before merging or
deploying. Every finding must reference observed files, lines, and concrete
failure scenarios.

## Procedure

### 1. Gather Diff & Run Deterministic Security Firewall
1. Inspect `git status`, `git diff --stat`, and the full diff (`git diff` or `git diff <base>...HEAD`).
2. Run `python "$HOME/.gemini/config/plugins/dev-agent/scripts/preflight_check.py" .` and `python "$HOME/.gemini/config/plugins/dev-agent/scripts/security_firewall.py" . --diff-only` (or MCP `run_security_oracle` + `check_business_logic_surface`) to surface secrets, Python/JS AST sinks, external SAST findings, and high-risk business-logic domains.
3. Run the repo's lint, typecheck, and test commands (plus `check_monotonicity_snapshot(action="verify", ...)` when iterative fixes occurred).

### 2. Multi-Pass Audit & Conditional Red-Team Escalation
Consult [security-owasp-checklist.md](./references/security-owasp-checklist.md) and review across 4 lenses:
1. **Correctness & Edge Cases**: Off-by-one errors, null/undefined handling, async race conditions, missing `await`, unclosed resources, timezone/currency precision, non-idempotent retries.
2. **Security (OWASP Top 10 & Supply Chain)**: Broken access control / IDOR (missing ownership check), SQL/command/template injection, XSS, CSRF, SSRF, hardcoded secrets, overly permissive CORS, unverified dependencies, leaked stack traces or PII.
3. **Performance & Reliability**: N+1 DB queries, missing indexes on queried columns, unbounded `SELECT *` / payloads without pagination, missing external HTTP timeouts, blocking the async event loop.
4. **Maintainability & Tests**: Duplicated logic, unclear error handling, missing tests for new branches/failure paths, unintended changes outside scope.
5. **High-Risk Diff Escalation (`red-team-auditor`)**: If `check_business_logic_surface` reports `escalate_red_team: true` (auth, RBAC, payments, balance/ledger, webhooks, uploads, migrations, smart contracts), spawn an isolated `red-team-auditor` subagent (`agents/red-team-auditor.md`) to audit invariants with evidence-gated proof.

### 3. Output Review Report & Gate 3 Verdict
Group findings by severity:
- `🔴 Blocker / Critical`: Security flaw, data loss risk, broken build/tests, or crash — **must fix before merge/deploy**.
- `🟠 Major`: Logic bug, missing validation/auth edge case, N+1/scalability issue.
- `🟡 Minor`: Maintainability, missing test coverage, unclear naming.
- `💡 Nit`: Optional polish.

For each finding include: **File & Lines**, **Issue**, **Impact**, and **Concrete Fix**.
End with a clear verdict: **`GATE 3: APPROVE`** or **`GATE 3: CHANGES REQUESTED`**.
