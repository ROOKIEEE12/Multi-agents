# Dev Agent v2.0 (`dev-agent` — Adversarial Security Firewall Edition)

A security-first **Full-Lifecycle Software Developer** plugin for Antigravity combining a **Single-Loop Builder** with a **3-Gate Adversarial Security Firewall** grounded in 2025–2026 empirical SE & security research (`MAST`, `TDFlow`, `SCAFFOLD-CEGIS`, `IRIS`, `SAST-Genius`, `RepoGuard`, `LogicScan`).

## SDLC Workflow & Security Firewall Gates

1. **Gate 1 — Plan & Invariants (`dev-plan`)**: Inspects the repo, defines DB schemas/API contracts + **3–5 explicit Security & Business-Logic Invariants**, and requires plan approval before coding.
2. **Gate 2 — Supply Chain, TDD & Build (`dev-build`)**:
   - Verifies new PyPI/npm packages against live registries + **OSV.dev** before installation (anti-slopsquatting).
   - Uses isolated `spec-test-author` subagents for pre-code functional & negative exploit tests on sensitive flows.
   - Enforces **`SCAFFOLD-CEGIS` safety & test monotonicity** (`check_monotonicity_snapshot`) so fixes never break passing tests or add new flaws.
3. **Gate 3 — Multi-Oracle Audit & Red-Team (`dev-review`, `dev-firewall`)**: Runs deterministic Python AST + JS/TS + secret checks (plus optional `bandit`/`semgrep`/`gitleaks`), flags high-risk auth/payment/ledger surfaces, and escalates to an evidence-gated `red-team-auditor`.
4. **Gate 4 — Deploy (`dev-deploy`)**: Container/CI verification, `safety_gate.py` hook guards, explicit deploy confirmation, and rollback plan.

## Included Components

- **`mcp/security_server.py` & `mcp_config.json`**: Zero-dependency MCP server (`dev-agent-security`) exposing `verify_packages_supply_chain`, `run_security_oracle`, `check_monotonicity_snapshot`, and `check_business_logic_surface`.
- **`scripts/firewall_core.py` & `scripts/security_firewall.py`**: Pure-Python security engine & standalone CLI (`python scripts/security_firewall.py . --check-deps`).
- **`agents/spec-test-author.md` & `agents/red-team-auditor.md`**: Isolated adversarial verification personas (non-colluding test authoring & evidence-gated auditing).
- **`skills/dev-firewall/`**: Standalone security firewall skill usable on *any* repository or PR diff.
- **`skills/dev-clone/`**: High-fidelity website replication (`dev-clone` v2.0) with Playwright/CDP extraction (`scripts/clone_extract.mjs`), local font/media mirroring, animation/scroll telemetry, and `Shared-VS` + `pixelmatch` visual-diff verification (`scripts/clone_verify.mjs`).
- **`scripts/preflight_check.py` & `scripts/safety_gate.py`**: Stack/dependency detector, secret scanner, and Gate 4 hook guard.

### `dev-clone` v2.0 Setup

```bash
cd skills/dev-clone/scripts
npm install
npx playwright install chromium
```
