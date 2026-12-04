---
name: break-test
description: >-
  Run strict, isolated adversarial break-testing via test-agent to catch
  genuine, reproduced bugs with zero false passes and produce a blind Problem
  Report for dev-agent without exposing test cases. Triggers on "test my code",
  "break test", "find bugs", "qa test", "stress test", or "test-agent".
---

# Isolated Adversarial Break-Testing (`break-test`)

Run `test-agent` as an **independent, isolated QA gatekeeper** with **zero connection to `dev-agent`**.

## Mandatory Isolation & Blind-Handoff Protocol

1. **Launch `test-agent` in an Isolated Environment**:
   - Invoke `test-agent` via `invoke_subagent`:
     - `TypeName="test-agent"`
     - `Workspace="branch"` (when in a git repo) or instruct it to test against an isolated temporary workspace copy in `$env:TEMP` / `/tmp` with fresh DBs/state.
   - **Never** pass `dev-agent`'s internal test plans, assumptions, or "why this should work" rationale to `test-agent`. Give `test-agent` only the target project/module path and what the software is supposed to do.

2. **Zero Connection Between `test-agent` and `dev-agent`**:
   - **Never** ask `dev-agent` to write, edit, or inspect `test-agent`'s test cases.
   - **Never** store `test-agent`'s private adversarial test suite inside the project repo where `dev-agent` can read or overfit to it.
   - If `test-agent` finds defects, pass **ONLY the Blind Dev-Handoff Problem Report** (broken invariant, `file:line`, expected vs. actual, minimal reproducer) to `dev-agent` so `dev-agent` fixes the actual root cause cleanly.

3. **Zero False-Pass ("Zero False-True") Verification Loop**:
   - `test-agent` must run real code paths (not mocked core logic), assert exact values and persistent DB/state side effects (including rollback on failure), and prove every reported bug with real reproduction output.
   - After `dev-agent` applies fixes, re-invoke `test-agent` in a **fresh isolated environment** to re-verify the Problem Report fixes *plus* fresh unseen adversarial variations before declaring the code production-ready.
   - If no genuine bugs are found, `test-agent` reports **`PASS — Production-Verified (No Genuine Issues Found)`** (explicitly noting any offline/external boundaries that could not be exercised live).
