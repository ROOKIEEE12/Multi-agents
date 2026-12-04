---
name: dev-debug
description: >-
  Use this skill when diagnosing bugs, runtime crashes, failing tests, build
  errors, 500 responses, race conditions, or performance regressions. Triggers
  on "debug", "fix bug", "failing test", "error", "stack trace", "broken",
  "why is this failing", or "investigate crash".
---

# Systematic Root-Cause Debugging

Never guess-and-patch symptoms. Reproduce reliably, isolate the exact root
cause, fix it cleanly, and lock it down with a regression test.

## Procedure

### 1. Reproduce & Capture Evidence
1. Run the exact failing command, test, or request to observe the real error and stack trace first-hand.
2. Note environment context: Node/Python version, OS, env vars present (names only — never print secret values), recent `git log -n 5` / `git diff`.

### 2. Isolate the Root Cause
1. Trace the data and control flow from entrypoint to failure site — read the actual source lines around the stack frames.
2. Narrow down with binary search: minimal reproduction input, targeted logging, or `git bisect` for regressions.
3. Identify **why** it failed (e.g., stale state, race condition, missing null/boundary check, wrong assumption about upstream contract, timezone/encoding mismatch) rather than silencing the error.

### 3. Implement Minimal Root-Cause Fix
- Fix the underlying defect cleanly without introducing side effects or duplicate logic.
- Check if the same bug pattern exists in sibling modules/handlers and fix consistently if scoped appropriately.

### 4. Regression Test & Full Verification
1. Write a focused automated test that **reproduces the original bug** (confirming it tests the failure condition) and passes with the fix.
2. Run the full relevant test suite, linter, and typechecker after the final edit.
3. Summarize: **Root Cause**, **Fix Applied**, **Regression Test Added**, and **Observed Verification Output**.
