"""Repository stack detector and secret-hygiene preflight check for dev-agent."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import firewall_core as fc  # noqa: E402

IGNORE_DIRS = fc.IGNORE_DIRS
SECRET_PATTERNS = fc.SECRET_PATTERNS
MAX_SCAN_BYTES = fc.MAX_SCAN_BYTES


def run_git(repo: Path, args: list[str]) -> str | None:
    """Run a git command inside repo and return stdout, or None if unavailable."""
    try:
        res = subprocess.run(
            ["git", *args],
            cwd=str(repo),
            capture_output=True,
            text=True,
            timeout=5,
        )
        if res.returncode == 0:
            return res.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def detect_stack(repo: Path) -> dict:
    """Detect language, package manager, scripts, and CI/deploy configs."""
    info: dict = {
        "stacks": [],
        "packageManagers": [],
        "scripts": {},
        "deployConfigs": [],
    }

    pkg_path = repo / "package.json"
    if pkg_path.is_file():
        info["stacks"].append("node/js-ts")
        try:
            pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
            deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
            if "next" in deps:
                info["stacks"].append("nextjs")
            elif "react" in deps:
                info["stacks"].append("react")
            info["scripts"] = pkg.get("scripts", {})
        except (OSError, json.JSONDecodeError):
            pass

        for lock, pm in [
            ("pnpm-lock.yaml", "pnpm"),
            ("package-lock.json", "npm"),
            ("yarn.lock", "yarn"),
            ("bun.lockb", "bun"),
            ("bun.lock", "bun"),
        ]:
            if (repo / lock).is_file():
                info["packageManagers"].append(pm)

    if (repo / "pyproject.toml").is_file() or (repo / "requirements.txt").is_file():
        info["stacks"].append("python")
        for lock, pm in [("uv.lock", "uv"), ("poetry.lock", "poetry")]:
            if (repo / lock).is_file():
                info["packageManagers"].append(pm)

    for cfg in [
        "Dockerfile",
        "docker-compose.yml",
        "docker-compose.yaml",
        "compose.yml",
        "vercel.json",
        "wrangler.toml",
        "wrangler.jsonc",
    ]:
        if (repo / cfg).is_file():
            info["deployConfigs"].append(cfg)

    wf_dir = repo / ".github" / "workflows"
    if wf_dir.is_dir():
        for wf in sorted(wf_dir.glob("*.y*ml")):
            info["deployConfigs"].append(f".github/workflows/{wf.name}")

    return info


def scan_secrets(repo: Path) -> dict:
    """Check tracked .env files and scan non-ignored text files for secret tokens."""
    tracked_env: list[str] = []
    ls_env = run_git(repo, ["ls-files", ".env*"])
    if ls_env:
        for line in ls_env.splitlines():
            name = Path(line.strip()).name
            if name not in {".env.example", ".env.template", ".env.sample"}:
                tracked_env.append(line.strip())

    findings: list[dict] = []
    for root, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in IGNORE_DIRS]
        for fname in files:
            if fname.startswith(".env") and fname not in {".env.example", ".env.template", ".env.sample"}:
                continue
            fpath = Path(root) / fname
            try:
                if fpath.stat().st_size > MAX_SCAN_BYTES:
                    continue
                text = fpath.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for lineno, line in enumerate(text.splitlines(), start=1):
                for label, pattern in SECRET_PATTERNS:
                    if pattern.search(line):
                        rel = fpath.relative_to(repo).as_posix()
                        findings.append({"file": rel, "line": lineno, "type": label})

    return {"trackedEnvFiles": tracked_env, "secretMatches": findings}


def main() -> int:
    target = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    if not target.is_dir():
        print(json.dumps({"error": f"Directory not found: {target}"}))
        return 1

    git_branch = run_git(target, ["rev-parse", "--abbrev-ref", "HEAD"])
    git_status = run_git(target, ["status", "--short"])
    stack = detect_stack(target)
    hygiene = scan_secrets(target)
    declared_deps = fc.extract_declared_dependencies(target)
    scanners = fc.detect_available_scanners()

    report = {
        "root": str(target),
        "git": {
            "isRepo": git_branch is not None,
            "branch": git_branch,
            "dirtyFiles": len(git_status.splitlines()) if git_status else 0,
        },
        "stack": stack,
        "declaredDependencies": declared_deps,
        "availableScanners": scanners,
        "hygiene": hygiene,
    }
    print(json.dumps(report, indent=2))
    has_issues = bool(hygiene["trackedEnvFiles"] or hygiene["secretMatches"])
    return 2 if has_issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
