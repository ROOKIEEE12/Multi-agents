"""Optional PreToolUse safety gate for destructive git or production deploy commands."""

from __future__ import annotations

import json
import re
import sys

DANGEROUS_PATTERNS = [
    (r"\bgit\s+push\b.*(?:--force|-f\b)", "Force-pushing can overwrite remote history."),
    (r"\bgit\s+reset\s+--hard\b", "Hard reset discards uncommitted local work."),
    (r"\bgit\s+clean\s+-[a-zA-Z]*f", "git clean -f permanently deletes untracked files."),
    (r"--no-verify\b", "Skipping git hooks bypasses pre-commit/pre-push checks."),
    (r"\bvercel\s+(?:deploy\s+)?--prod\b", "Production Vercel deployment requires Gate 4 confirmation."),
    (r"\bwrangler\s+deploy\b", "Cloudflare Workers deployment requires Gate 4 confirmation."),
    (r"\bdocker\s+push\b", "Pushing container images requires Gate 4 confirmation."),
    (r"\bterraform\s+apply\b", "Applying Terraform infrastructure changes requires confirmation."),
    (r"(?:curl|wget)\b[^\n|]*\|\s*(?:ba)?sh\b", "Piping remote scripts directly into shell is high risk; download and inspect first."),
    (r"\b(?:irm|iwr|Invoke-WebRequest|Invoke-RestMethod)\b[^\n|]*\|\s*(?:iex|Invoke-Expression)\b", "Piping remote PowerShell directly into Invoke-Expression is high risk."),
    (r"\b(?:pip|pip3)\s+install\b[^\n]*--trusted-host\b", "Installing Python packages with --trusted-host disables TLS verification."),
]


def main() -> int:
    raw = sys.stdin.read().strip()
    try:
        payload = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        payload = {}

    cmd = str(payload.get("toolCall", {}).get("args", {}).get("CommandLine", ""))
    for pattern, reason in DANGEROUS_PATTERNS:
        if re.search(pattern, cmd, flags=re.IGNORECASE):
            print(json.dumps({"decision": "force_ask", "reason": f"Dev Agent Gate 4: {reason}"}))
            return 0

    print(json.dumps({"decision": "ask"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
