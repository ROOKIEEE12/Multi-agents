---
name: dev-build
description: >-
  Use this skill when implementing features, writing backend or frontend code,
  creating database migrations, building APIs or UI components, or writing
  automated tests after planning. Triggers on "implement", "build", "code",
  "create endpoint", "add feature", "write tests", "migrate", or "refactor".
---

# Full-Stack Development & Verification (Gate 2)

Implement approved plans cleanly in small, testable vertical slices across
React/Next.js, Node.js/Python, SQL, and Docker.

## Procedure

### 1. Confirm Gate 1, Supply Chain & Spec-Locked Tests
- Verify the task has an approved Engineering Plan (or is an unambiguous single-file fix).
- Check `git status` so unrelated local changes are never overwritten or mixed up.
- **Verify New Dependencies First (Anti-Slopsquatting):** Before installing any LLM-suggested package (`pip install`, `npm install`, `pnpm add`), call `verify_packages_supply_chain` (or `python "$HOME/.gemini/config/plugins/dev-agent/scripts/security_firewall.py" . --check-deps`) to confirm live registry existence, publisher age, and zero critical OSV CVEs.
- **Spec-Locked Test Isolation (`TDFlow` pattern):** For non-trivial features or sensitive auth/payment/backend logic, delegate pre-code functional + negative exploit tests to an isolated `spec-test-author` subagent (using `agents/spec-test-author.md`) *before* implementing production code.

### 2. Build in Vertical Slices
Implement end-to-end in dependency order so types and contracts stay aligned:
1. **Contracts & Schemas**: TypeScript interfaces/Zod schemas or Python Pydantic models first.
2. **Data Layer & Migrations**: Schema changes + reversible migrations; use parameterized queries/ORM bindings only (never string-interpolated SQL).
3. **Domain & API Layer**: Business logic in small pure/modular helpers; explicit authn/authz checks at entrypoints; structured error responses; timeouts on external calls.
4. **Frontend / UI Layer**: Respect server vs client component boundaries (e.g., Next.js App Router: keep secrets & DB calls server-only); handle loading, empty, error, and optimistic states cleanly.
5. **Automated Tests**: Write unit tests for core logic/edge cases and integration/API tests for critical paths and auth boundaries.

### 3. Stack Hygiene Guardrails
- **JS/TS (`React`, `Next.js`, `Node`)**: Strict types (no blind `any`), validate `req.json()` / form payloads with Zod/Valibot, sanitize rendered HTML, check `NEXT_PUBLIC_` vars never hold secrets.
- **Python (`FastAPI`, `Django`, `Scripts`)**: Type hints, Pydantic validation, async-safe I/O (never block event loop with sync `requests`/`time.sleep` in async handlers), context-managed DB sessions.
- **SQL (`Postgres`, `SQLite`, `MySQL`)**: Index foreign keys and filter/sort columns; paginate list queries; prevent N+1 loops; wrap multi-step writes in transactions.

### 4. Local Verification & Monotonicity Loop (Mandatory)
1. **Record Baseline (`SCAFFOLD-CEGIS`):** Call `check_monotonicity_snapshot(action="record", ...)` before iterative fixes so later patches never drop passing tests or add vulnerabilities.
2. After your final edit, run the repo's verification commands (adapted to the project):
   - **Formatter / Linter** (e.g., `npm run lint`, `ruff check .`)
   - **Typecheck** (e.g., `npx tsc --noEmit`, `mypy` / `pyright`)
   - **Tests** (e.g., `npm test`, `pytest`)
   - **Security Oracle** (`python "$HOME/.gemini/config/plugins/dev-agent/scripts/security_firewall.py" . --diff-only` or MCP `run_security_oracle`)
   - **Production Build** (e.g., `npm run build` when UI/bundler/types changed)
3. **Verify Monotonicity:** Call `check_monotonicity_snapshot(action="verify", ...)` — if `REGRESSION_REJECTED`, revert the breaking change instead of deleting assertions or defensive checks. Fix every reported error and re-run until green before proceeding to `dev-review` (Gate 3).
