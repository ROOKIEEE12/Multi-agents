"""CLI entrypoint for running dev-agent v2.0 deterministic security firewall checks."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import firewall_core as fc  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Run dev-agent v2.0 security firewall checks.")
    parser.add_argument("repo", nargs="?", default=".", help="Path to repository root (default: .)")
    parser.add_argument("--diff-only", action="store_true", help="Scan only git changed/untracked files")
    parser.add_argument("--base-ref", default="HEAD", help="Git ref for --diff-only (default: HEAD)")
    parser.add_argument("--no-external", action="store_true", help="Skip optional external scanners (bandit/semgrep)")
    parser.add_argument("--check-deps", action="store_true", help="Also verify declared PyPI/npm deps against registries & OSV")
    args = parser.parse_args()

    oracle = fc.run_security_oracle(
        args.repo,
        diff_only=args.diff_only,
        base_ref=args.base_ref,
        include_external=not args.no_external,
    )
    surface = fc.check_business_logic_surface(args.repo, base_ref=args.base_ref)
    payload: dict = {"oracle": oracle, "business_logic_surface": surface}

    exit_code = 0 if oracle.get("gate_passed", False) else 2

    if args.check_deps:
        deps = fc.extract_declared_dependencies(Path(args.repo).resolve())
        dep_reports: dict = {}
        for eco in ("pypi", "npm"):
            if deps.get(eco):
                rep = fc.verify_packages_supply_chain(deps[eco], ecosystem=eco)
                dep_reports[eco] = rep
                if rep.get("flagged_count", 0) > 0:
                    exit_code = 2
        payload["supply_chain"] = dep_reports

    print(json.dumps(payload, indent=2))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
