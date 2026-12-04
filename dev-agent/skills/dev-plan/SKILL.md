---
name: dev-plan
description: >-
  Use this skill when designing, architecting, or planning any new application,
  feature, API, database schema, major refactor, or system integration before
  writing production code. Triggers on "plan", "architect", "design", "spec",
  "build a new feature", "how should we structure", "ADR", or "database schema".
---

# Software Architecture & Engineering Plan (Gate 1)

Act like a Staff Software Engineer: resolve ambiguity, inspect existing code and
constraints first, and get explicit plan approval before editing production
files.

## Procedure

### 1. Codebase & Stack Discovery
1. Run `python "$HOME/.gemini/config/plugins/dev-agent/scripts/preflight_check.py" .` (or inspect project manifests directly) to identify:
   - Language/framework (`package.json`, `pyproject.toml`, `next.config.*`, etc.)
   - Package manager & lockfile (`pnpm`, `npm`, `bun`, `uv`, `poetry`, `pip`)
   - Database/ORM (`prisma`, `drizzle`, `sqlalchemy`, `alembic`, raw SQL)
   - Test runner, linter, typechecker, and existing CI/deploy config
2. Read the existing modules adjacent to the requested change to understand naming, error-handling, auth, and folder conventions.

### 2. Clarify Ambiguities (Do Not Guess Critical Decisions)
If requirements leave open auth model, multi-tenancy, backward compatibility, data retention, or deployment target, ask concise clarifying questions before finalizing the design.

### 3. Design the Technical Spec
Consult [architecture-checklist.md](./references/architecture-checklist.md) for stack-specific checks, then define:
1. **Scope & Non-Goals**: What is included now vs explicitly deferred.
2. **Module & File Map**: Exact files to create or modify and their responsibilities.
3. **Data Model & Migrations**: Tables/columns/indexes/constraints, plus backward-compatible migration & rollback notes.
4. **API / Interface Contracts**: Routes/actions/events, request/response schemas, validation rules, authz checks, and error codes.
5. **Security & Business-Logic Invariants (`LogicScan`)**: List 3–5 non-negotiable invariants for sensitive flows (e.g., server-side ownership checks/anti-IDOR, atomic DB transactions & idempotency for payments/balances, SSRF private-IP blocks, zero client-secret leaks) plus new dependencies to verify via `verify_packages_supply_chain` before installation.
6. **Edge Cases & Failure Modes**: Timeouts, idempotency, concurrency/race conditions, pagination, empty/error UI states.
7. **Verification Plan**: Exact unit, integration, security exploit/negative tests, E2E, and firewall checks that will prove correctness.

### 4. Present Engineering Plan & Gate 1 Approval
- For multi-file or greenfield projects, write the plan as a markdown **Implementation Plan artifact** (`RequestFeedback: true`) or structured markdown summary for medium tasks:

```markdown
## Engineering Plan: <Title>
- **Goal & Non-Goals:** ...
- **Architecture & File Map:** ...
- **Data Model / Migrations:** ...
- **API & Auth Boundaries:** ...
- **Edge Cases & Rollback:** ...
- **Verification Commands:** ...
```

- **Gate 1 Rule:** Stop and ask the user to approve the plan (or request changes) before writing production code. Once approved, transition to `dev-build`.
