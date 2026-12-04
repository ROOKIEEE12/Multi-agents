# Test Agent (`test-agent`)

An **independent, isolated Principal QA & Production Gatekeeper** plugin for Antigravity — completely decoupled from `dev-agent`.

## Architecture & Guarantees

- **Zero Connection to `dev-agent`**: `dev-agent` never sees `test-agent`'s private adversarial test suites or edge-case matrices. `test-agent` outputs a **Blind Dev-Handoff Problem Report** containing only verified bugs (`file:line`, broken invariant, expected vs. actual, minimal reproducer) so `dev-agent` fixes root causes instead of gaming tests.
- **Isolated Clean-Room Execution**: Runs in an isolated branch/temp copy with fresh databases, clean temp directories, and zero shared state.
- **Zero False-Pass ("Zero False-True") Rigor**:
  - Tests real code paths, real DB/persistence, and real validation (no mocking away core logic).
  - Verifies exact values, schemas, concurrency/race safety, and rollback on failure (zero partial mutations).
  - Never uses weak assertions or skipped tests, and explicitly flags any unreached external boundary as `UNVERIFIED`.
- **100% Genuine Findings Only**: Every reported defect is reproduced and proven. If the code passes all adversarial checks cleanly, it returns `PASS — Production-Verified (No Genuine Issues Found)`.

## Components

- `agents/test-agent.md`: Isolated Principal QA subagent (`subagent: true`, `mainAgent: false`).
- `skills/break-test/SKILL.md`: `break-test` workflow enforcing isolated execution and blind Problem Report handoff to `dev-agent`.
