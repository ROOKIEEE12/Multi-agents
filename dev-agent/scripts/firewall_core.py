"""Deterministic security firewall core for dev-agent v2.0.

Provides pure-Python (stdlib-only) security checks with zero external binary
requirements, plus automatic integration with optional local CLI scanners
(semgrep, bandit, ruff, gitleaks, osv-scanner) when installed:
  - Supply-chain / slopsquatting verification via live PyPI/npm + OSV.dev APIs
  - Python AST taint/sink static security analysis + JS/TS static rules
  - SCAFFOLD-CEGIS safety & test monotonicity snapshots
  - Business-logic / fintech / auth high-risk surface detection
"""

from __future__ import annotations

import ast
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

IGNORE_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".next",
    "dist",
    "build",
    ".turbo",
    ".wrangler",
    ".vercel",
    ".pytest_cache",
}

SECRET_PATTERNS = [
    ("AWS Access Key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("GitHub Token", re.compile(r"\b(?:ghp_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("Private Key Header", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("Stripe Live Key", re.compile(r"\bsk_live_[0-9a-zA-Z]{20,}\b")),
    ("Google API Key", re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b")),
    ("Anthropic Key", re.compile(r"\bsk-ant-[A-Za-z0-9\-_]{20,}\b")),
]

MAX_SCAN_BYTES = 512 * 1024
OPTIONAL_SCANNERS = ("semgrep", "bandit", "ruff", "gitleaks", "osv-scanner")
SNAPSHOT_ROOT = Path.home() / ".gemini" / "antigravity" / "plugin_data" / "dev-agent" / "snapshots"

JS_EXTENSIONS = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}
PY_EXTENSIONS = {".py"}
CODE_SURFACE_EXTENSIONS = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs",
    ".sql", ".prisma", ".sol", ".go", ".rs", ".java", ".rb", ".php", ".cs",
}

# Compiled regexes for JS/TS security patterns
JS_RULES: list[tuple[str, str, str, re.Pattern[str]]] = [
    (
        "JS-EXEC-002",
        "CRITICAL",
        "Dynamic code execution via eval() or new Function() risks RCE/XSS.",
        re.compile(r"\b(?:eval\s*\(|new\s+Function\s*\()"),
    ),
    (
        "JS-XSS-001",
        "HIGH",
        "Unsanitized HTML injection sink (dangerouslySetInnerHTML or innerHTML).",
        re.compile(r"(?:dangerouslySetInnerHTML\b|\.innerHTML\s*=)"),
    ),
    (
        "JS-CMD-003",
        "CRITICAL",
        "Shell execution via exec()/execSync() with dynamic interpolation risks command injection.",
        re.compile(r"\b(?:exec|execSync)\s*\(\s*`[^`]*\$\{"),
    ),
    (
        "JS-SQLI-004",
        "CRITICAL",
        "Raw SQL template interpolation inside .query()/$queryRawUnsafe() risks SQL injection.",
        re.compile(r"(?:\.\$?query(?:RawUnsafe)?\s*\(\s*`[^`]*\$\{)"),
    ),
    (
        "JS-CLIENT-SECRET-005",
        "CRITICAL",
        "Client-exposed env prefix (NEXT_PUBLIC_/VITE_/REACT_APP_) appears to hold a secret/token.",
        re.compile(
            r"\b(?:NEXT_PUBLIC_|VITE_|REACT_APP_)[A-Z0-9_]*(?:SECRET|PRIVATE|TOKEN|PASSWORD|API_KEY)\b"
        ),
    ),
    (
        "JS-TLS-006",
        "CRITICAL",
        "TLS certificate verification disabled (rejectUnauthorized: false).",
        re.compile(r"rejectUnauthorized\s*:\s*false\b"),
    ),
]

RISK_SURFACE_RULES: dict[str, dict[str, Any]] = {
    "auth_access": {
        "patterns": re.compile(
            r"\b(?:auth|login|logout|jwt|session|oauth|rbac|permission|authorize|is_admin|role)\b",
            re.IGNORECASE,
        ),
        "invariants": [
            "Every protected handler verifies session/token validity AND server-side resource ownership (anti-IDOR).",
            "Never trust client-supplied userId, role, or isAdmin flags.",
        ],
    },
    "payments_ledger": {
        "patterns": re.compile(
            r"\b(?:payment|stripe|billing|checkout|wallet|ledger|balance|withdraw|transfer|refund|webhook|idempotency)\b",
            re.IGNORECASE,
        ),
        "invariants": [
            "Balance debit/credit runs atomically inside a DB transaction with row lock or conditional update (balance >= amount).",
            "Mutations and webhooks enforce idempotency keys and cryptographic signature verification.",
        ],
    },
    "data_migrations": {
        "patterns": re.compile(
            r"(?:alembic|prisma[/\\]migrations|drizzle|\bCREATE\s+TABLE\b|\bALTER\s+TABLE\b|\bDROP\s+(?:TABLE|COLUMN)\b)",
            re.IGNORECASE,
        ),
        "invariants": [
            "Schema changes remain backward-compatible and have a tested rollback path.",
        ],
    },
    "smart_contracts": {
        "patterns": re.compile(
            r"(?:\bpragma\s+solidity\b|\bmsg\.sender\b|\bdelegatecall\b|\btx\.origin\b)",
            re.IGNORECASE,
        ),
        "invariants": [
            "Follow Checks-Effects-Interactions, enforce ReentrancyGuard, and verify total supply/vault solvency invariants.",
        ],
    },
    "upload_ssrf": {
        "patterns": re.compile(
            r"\b(?:multipart|presigned|file_upload|upload_file|requests\.(?:get|post)|urllib\.request\.urlopen|fetch\s*\()\b",
            re.IGNORECASE,
        ),
        "invariants": [
            "User-supplied URLs block private/link-local IPs (SSRF); uploads validate MIME, size, and randomized storage keys.",
        ],
    },
}


def run_cmd(cmd: list[str], cwd: Path, timeout: int = 15) -> tuple[int, str, str]:
    """Run a subprocess safely without shell=True and return (returncode, stdout, stderr)."""
    try:
        res = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
        return res.returncode, res.stdout.strip(), res.stderr.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, "", str(exc)


def detect_available_scanners() -> dict[str, str | None]:
    """Discover which external security/lint CLI tools exist in PATH."""
    return {tool: shutil.which(tool) for tool in OPTIONAL_SCANNERS}


def extract_declared_dependencies(repo: Path) -> dict[str, list[str]]:
    """Extract top-level declared dependencies from package.json, requirements*.txt, and pyproject.toml."""
    deps: dict[str, list[str]] = {"pypi": [], "npm": []}

    pkg_path = repo / "package.json"
    if pkg_path.is_file():
        try:
            data = json.loads(pkg_path.read_text(encoding="utf-8"))
            seen_npm: set[str] = set()
            for sec in ("dependencies", "devDependencies"):
                for name in (data.get(sec) or {}).keys():
                    if name not in seen_npm:
                        seen_npm.add(name)
                        deps["npm"].append(name)
        except (OSError, json.JSONDecodeError):
            pass

    seen_py: set[str] = set()
    for req_file in sorted(repo.glob("requirements*.txt")):
        try:
            for raw in req_file.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = raw.split("#", 1)[0].strip()
                if not line or line.startswith(("-", "git+", "http://", "https://")):
                    continue
                name = _normalize_pkg_name(line, "pypi")
                if name and name not in seen_py:
                    seen_py.add(name)
                    deps["pypi"].append(name)
        except OSError:
            pass

    pyproject = repo / "pyproject.toml"
    if pyproject.is_file():
        try:
            text = pyproject.read_text(encoding="utf-8", errors="ignore")
            in_deps = False
            for line in text.splitlines():
                stripped = line.strip()
                if stripped.startswith("dependencies") and "[" in stripped:
                    in_deps = True
                if in_deps:
                    for match in re.findall(r'["\']([A-Za-z0-9_.-]+[^"\']*)["\']', stripped):
                        name = _normalize_pkg_name(match, "pypi")
                        if name and name not in seen_py:
                            seen_py.add(name)
                            deps["pypi"].append(name)
                    if "]" in stripped:
                        in_deps = False
        except OSError:
            pass

    return deps


def _normalize_pkg_name(spec: str, ecosystem: str) -> str:
    """Normalize a dependency specification string down to the canonical package name."""
    cleaned = spec.strip()
    if not cleaned:
        return ""
    if ecosystem == "npm":
        # Preserve @scope/pkg while stripping @version suffix
        if cleaned.startswith("@"):
            parts = cleaned.split("/")
            if len(parts) >= 2:
                scope_pkg = f"{parts[0]}/{parts[1].split('@')[0]}"
                return scope_pkg.strip()
        return re.split(r"[@=<>!~\s]", cleaned, maxsplit=1)[0].strip()

    # PyPI: strip extras and version operators
    base = re.split(r"[;\[\s=<>!~]", cleaned, maxsplit=1)[0].strip()
    return base


def _curl_json_fallback(url: str, method: str, body: bytes | None, timeout: int) -> tuple[int, Any]:
    """Windows Schannel curl fallback when Python OpenSSL hits strict local CA chains."""
    curl_bin = shutil.which("curl.exe") or shutil.which("curl")
    if not curl_bin:
        raise OSError("curl not available")
    cmd = [curl_bin, "-sS", "-L", "--max-time", str(timeout), "-w", "\n%{http_code}", "-X", method]
    if body is not None:
        cmd.extend(["-H", "Content-Type: application/json", "--data-raw", body.decode("utf-8")])
    cmd.append(url)
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 2, encoding="utf-8", errors="replace")
    if res.returncode != 0:
        raise OSError(res.stderr.strip() or f"curl exited {res.returncode}")
    lines = res.stdout.rsplit("\n", 1)
    raw_body = lines[0] if len(lines) == 2 else ""
    code = int(lines[1].strip()) if len(lines) == 2 and lines[1].strip().isdigit() else 0
    return code, json.loads(raw_body) if raw_body.strip() else {}


def _http_json(url: str, method: str = "GET", payload: dict | None = None, timeout: int = 8) -> tuple[int, Any]:
    """Fetch JSON over HTTPS with stdlib urllib and Windows curl fallback."""
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"User-Agent": "dev-agent-security-firewall/2.0"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace") if err.fp else ""
        try:
            parsed = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            parsed = {}
        return err.code, parsed
    except (urllib.error.URLError, *ssl_error_tuple()):
        return _curl_json_fallback(url, method, body, timeout)


def ssl_error_tuple() -> tuple[type[BaseException], ...]:
    import ssl
    return (ssl.SSLError, TimeoutError, OSError)


def _extract_pinned_version(spec: str) -> str | None:
    """Extract explicit exact version pin (e.g. '==1.2.3' or '@1.2.3') if present."""
    match = re.search(r"==\s*([A-Za-z0-9._+-]+)", spec)
    if match:
        return match.group(1)
    if spec.startswith("@"):
        parts = spec.split("/")
        if len(parts) >= 2 and "@" in parts[1]:
            ver = parts[1].split("@", 1)[1].lstrip("^~>=< ")
            return ver or None
    elif "@" in spec:
        ver = spec.split("@", 1)[1].lstrip("^~>=< ")
        return ver or None
    return None


def verify_packages_supply_chain(
    packages: list[str],
    ecosystem: str = "pypi",
    http_client: Any = None,
) -> dict[str, Any]:
    """Verify package existence (anti-slopsquatting), age, and version-scoped OSV.dev CVEs."""
    eco = ecosystem.lower().strip()
    if eco not in {"pypi", "npm"}:
        return {"error": f"Unsupported ecosystem '{ecosystem}'. Use 'pypi' or 'npm'."}

    fetcher = http_client or _http_json
    osv_eco = "PyPI" if eco == "pypi" else "npm"
    results: list[dict[str, Any]] = []
    blocked_count = 0
    offline_count = 0

    for raw_pkg in packages:
        name = _normalize_pkg_name(raw_pkg, eco)
        if not name:
            continue
        pinned_ver = _extract_pinned_version(raw_pkg)

        reg_url = (
            f"https://pypi.org/pypi/{urllib.parse.quote(name)}/json"
            if eco == "pypi"
            else f"https://registry.npmjs.org/{urllib.parse.quote(name, safe='@/')}"
        )
        entry: dict[str, Any] = {
            "package": name,
            "ecosystem": eco,
            "version_checked": pinned_ver,
            "exists": None,
            "status": "OK",
            "risk": "LOW",
            "warnings": [],
            "osv_vulns": [],
        }

        try:
            code, meta = fetcher(reg_url, "GET", None, 8)
            if code == 404:
                entry["exists"] = False
                entry["status"] = "NOT_FOUND"
                entry["risk"] = "CRITICAL"
                entry["warnings"].append(
                    "Package does not exist on live registry (potential LLM slopsquatting vector)."
                )
                blocked_count += 1
                results.append(entry)
                continue
            if code >= 400 or not isinstance(meta, dict):
                entry["status"] = "REGISTRY_ERROR"
                entry["risk"] = "MEDIUM"
                entry["warnings"].append(f"Registry returned HTTP {code}.")
            else:
                entry["exists"] = True
                _inspect_registry_metadata(meta, eco, entry)
        except Exception as exc:
            entry["status"] = "OFFLINE_UNVERIFIED"
            entry["risk"] = "MEDIUM"
            entry["warnings"].append(f"Network unavailable during registry lookup: {exc}")
            offline_count += 1
            results.append(entry)
            continue

        # Check OSV.dev vulnerabilities (scoped to pinned or latest version when available)
        try:
            osv_payload: dict[str, Any] = {"package": {"name": name, "ecosystem": osv_eco}}
            if entry.get("version_checked"):
                osv_payload["version"] = entry["version_checked"]
            osv_code, osv_data = fetcher("https://api.osv.dev/v1/query", "POST", osv_payload, 8)
            if osv_code == 200 and isinstance(osv_data, dict):
                vulns = osv_data.get("vulns") or []
                for v in vulns[:10]:
                    entry["osv_vulns"].append(
                        {"id": v.get("id"), "summary": v.get("summary") or v.get("details", "")[:140]}
                    )
                if vulns:
                    entry["status"] = "VULNERABLE"
                    entry["risk"] = "HIGH"
                    entry["warnings"].append(f"{len(vulns)} known OSV advisory(ies) found.")
        except Exception as exc:
            entry["warnings"].append(f"OSV lookup skipped/offline: {exc}")

        if entry["risk"] in {"CRITICAL", "HIGH"}:
            blocked_count += 1
        results.append(entry)

    return {
        "ecosystem": eco,
        "checked": len(results),
        "flagged_count": blocked_count,
        "offline_count": offline_count,
        "approved": blocked_count == 0 and offline_count == 0,
        "results": results,
    }


def _inspect_registry_metadata(meta: dict[str, Any], eco: str, entry: dict[str, Any]) -> None:
    """Inspect package age and repository/source metadata for suspicious brand-new packages."""
    now = dt.datetime.now(dt.timezone.utc)
    created_dt: dt.datetime | None = None

    if eco == "pypi":
        if not entry.get("version_checked"):
            latest = (meta.get("info") or {}).get("version")
            if isinstance(latest, str) and latest:
                entry["version_checked"] = latest
        releases = meta.get("releases") or {}
        dates: list[str] = []
        for files in releases.values():
            if isinstance(files, list):
                for f in files:
                    if isinstance(f, dict) and f.get("upload_time_iso_8601"):
                        dates.append(f["upload_time_iso_8601"])
        if dates:
            first = sorted(dates)[0].replace("Z", "+00:00")
            try:
                created_dt = dt.datetime.fromisoformat(first)
            except ValueError:
                created_dt = None
    else:
        if not entry.get("version_checked"):
            latest = (meta.get("dist-tags") or {}).get("latest")
            if isinstance(latest, str) and latest:
                entry["version_checked"] = latest
        time_map = meta.get("time") or {}
        created_raw = time_map.get("created")
        if isinstance(created_raw, str):
            try:
                created_dt = dt.datetime.fromisoformat(created_raw.replace("Z", "+00:00"))
            except ValueError:
                created_dt = None

    if created_dt is not None:
        age_days = (now - created_dt).days
        entry["age_days"] = age_days
        if age_days < 14:
            entry["risk"] = "HIGH"
            entry["status"] = "SUSPICIOUS_NEW"
            entry["warnings"].append(
                f"Package is only {age_days} day(s) old — verify publisher authenticity before installing."
            )


def _get_call_name(node: ast.Call) -> str:
    """Resolve dotted callee name for an ast.Call node."""
    func = node.func
    parts: list[str] = []
    while isinstance(func, ast.Attribute):
        parts.append(func.attr)
        func = func.value
    if isinstance(func, ast.Name):
        parts.append(func.id)
    return ".".join(reversed(parts))


def _is_dynamic_sql_arg(arg: ast.expr) -> bool:
    """Return True if an AST expression constructs a SQL string via formatting or concatenation."""
    if isinstance(arg, ast.JoinedStr):
        return True
    if isinstance(arg, ast.BinOp) and isinstance(arg.op, (ast.Mod, ast.Add)):
        return True
    if isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute) and arg.func.attr == "format":
        return True
    return False


def _kw_bool(node: ast.Call, kw_name: str) -> bool | None:
    """Extract constant boolean keyword argument from an ast.Call if present."""
    for kw in node.keywords:
        if kw.arg == kw_name and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, bool):
            return kw.value.value
    return None


def _has_kw(node: ast.Call, kw_name: str) -> bool:
    return any(kw.arg == kw_name for kw in node.keywords)


def scan_python_ast(text: str, rel_path: str) -> list[dict[str, Any]]:
    """Run deterministic AST-based security analysis on a Python source file."""
    findings: list[dict[str, Any]] = []
    try:
        tree = ast.parse(text, filename=rel_path)
    except SyntaxError:
        return findings

    def add(rule_id: str, severity: str, lineno: int, message: str) -> None:
        findings.append(
            {
                "engine": "dev-agent-ast",
                "rule_id": rule_id,
                "severity": severity,
                "file": rel_path,
                "line": lineno,
                "message": message,
            }
        )

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        callee = _get_call_name(node)

        if callee in {"eval", "exec"}:
            add("PY-EXEC-001", "CRITICAL", node.lineno, f"Dangerous dynamic code execution via {callee}().")

        elif callee in {"pickle.loads", "pickle.load", "marshal.loads", "marshal.load"}:
            add(
                "PY-DESERIALIZE-002",
                "CRITICAL",
                node.lineno,
                f"Unsafe deserialization via {callee}() can execute arbitrary code.",
            )

        elif callee == "yaml.load":
            has_safe = False
            for kw in node.keywords:
                if kw.arg == "Loader" and "SafeLoader" in ast.dump(kw.value):
                    has_safe = True
            if not has_safe:
                add(
                    "PY-DESERIALIZE-002",
                    "CRITICAL",
                    node.lineno,
                    "yaml.load() without SafeLoader permits arbitrary code execution; use yaml.safe_load().",
                )

        elif callee in {"os.system", "os.popen"}:
            add(
                "PY-CMD-003",
                "CRITICAL",
                node.lineno,
                f"Shell command call {callee}() risks command injection; use subprocess with shell=False.",
            )

        elif callee.startswith("subprocess.") and _kw_bool(node, "shell") is True:
            add(
                "PY-CMD-003",
                "CRITICAL",
                node.lineno,
                f"{callee}(..., shell=True) risks command injection; pass argument list with shell=False.",
            )

        elif callee.endswith((".execute", ".executemany")) and node.args and _is_dynamic_sql_arg(node.args[0]):
            add(
                "PY-SQLI-004",
                "CRITICAL",
                node.lineno,
                "Dynamic string formatting/concatenation inside SQL execute() risks SQL injection; use parameterized queries.",
            )

        elif callee in {"hashlib.md5", "hashlib.sha1"} and _kw_bool(node, "usedforsecurity") is not False:
            add(
                "PY-CRYPTO-005",
                "MEDIUM",
                node.lineno,
                f"Weak digest {callee}() used without usedforsecurity=False.",
            )

        elif (
            callee in {"requests.get", "requests.post", "requests.put", "requests.delete", "requests.request", "urllib.request.urlopen"}
            and not _has_kw(node, "timeout")
        ):
            add(
                "PY-HTTP-006",
                "MEDIUM",
                node.lineno,
                f"Outbound HTTP call {callee}() omits timeout= and can hang indefinitely.",
            )

        if callee.startswith(("requests.", "httpx.")) and _kw_bool(node, "verify") is False:
            add(
                "PY-TLS-007",
                "HIGH",
                node.lineno,
                f"{callee}(..., verify=False) disables TLS certificate verification.",
            )

        if callee == "tempfile.mktemp":
            add(
                "PY-TEMP-008",
                "MEDIUM",
                node.lineno,
                "tempfile.mktemp() is vulnerable to TOCTOU races; use NamedTemporaryFile or mkstemp.",
            )

    return findings


def scan_js_ts(text: str, rel_path: str) -> list[dict[str, Any]]:
    """Scan JS/TS source lines for dangerous XSS, RCE, SQLi, TLS, and client-secret sinks."""
    findings: list[dict[str, Any]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*"):
            continue
        for rule_id, severity, message, pattern in JS_RULES:
            if pattern.search(line):
                if rule_id == "JS-CLIENT-SECRET-005" and "PUBLIC_KEY" in line:
                    continue
                findings.append(
                    {
                        "engine": "dev-agent-js",
                        "rule_id": rule_id,
                        "severity": severity,
                        "file": rel_path,
                        "line": lineno,
                        "message": message,
                    }
                )
    return findings


def scan_secrets_in_text(text: str, rel_path: str) -> list[dict[str, Any]]:
    """Detect high-confidence hardcoded secret tokens in a file."""
    findings: list[dict[str, Any]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for label, pattern in SECRET_PATTERNS:
            if pattern.search(line):
                findings.append(
                    {
                        "engine": "dev-agent-secrets",
                        "rule_id": f"SECRET-{label.upper().replace(' ', '-')}",
                        "severity": "CRITICAL",
                        "file": rel_path,
                        "line": lineno,
                        "message": f"Potential hardcoded {label} detected.",
                    }
                )
    return findings


def _get_changed_files(repo: Path, base_ref: str) -> list[Path] | None:
    """Return changed existing file paths via git diff + untracked status, or None if not a git repo."""
    rc, branch, _ = run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], repo)
    if rc != 0 or not branch:
        return None
    files: set[Path] = set()
    for git_args in (["diff", "--name-only", base_ref], ["diff", "--cached", "--name-only"], ["ls-files", "--others", "--exclude-standard"]):
        c, out, _ = run_cmd(["git", *git_args], repo)
        if c == 0 and out:
            for rel in out.splitlines():
                candidate = (repo / rel.strip()).resolve()
                if candidate.is_file():
                    files.add(candidate)
    return sorted(files)


def _iter_repo_files(repo: Path) -> list[Path]:
    """Walk repo files safely skipping ignored vendor/build directories."""
    collected: list[Path] = []
    for root, dirs, filenames in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in IGNORE_DIRS]
        for fname in filenames:
            fpath = Path(root) / fname
            try:
                if fpath.stat().st_size <= MAX_SCAN_BYTES:
                    collected.append(fpath)
            except OSError:
                continue
    return collected


def _run_optional_external_scanners(repo: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """Run locally installed bandit/semgrep/ruff JSON checks when available."""
    findings: list[dict[str, Any]] = []
    executed: list[str] = []
    available = detect_available_scanners()

    if available.get("bandit"):
        rc, out, _ = run_cmd(["bandit", "-r", ".", "-f", "json", "-q"], repo, timeout=25)
        if rc in {0, 1} and out.startswith("{"):
            executed.append("bandit")
            try:
                data = json.loads(out)
                for issue in data.get("results", []):
                    findings.append(
                        {
                            "engine": "bandit",
                            "rule_id": issue.get("test_id", "BANDIT"),
                            "severity": str(issue.get("issue_severity", "MEDIUM")).upper(),
                            "file": str(issue.get("filename", "")).lstrip("./\\"),
                            "line": int(issue.get("line_number", 0) or 0),
                            "message": issue.get("issue_text", ""),
                        }
                    )
            except json.JSONDecodeError:
                pass

    if available.get("semgrep"):
        rc, out, _ = run_cmd(["semgrep", "scan", "--config", "auto", "--json", "--quiet", "."], repo, timeout=45)
        if rc in {0, 1} and out.startswith("{"):
            executed.append("semgrep")
            try:
                data = json.loads(out)
                for res in data.get("results", []):
                    sev = str(res.get("extra", {}).get("severity", "WARNING")).upper()
                    mapped_sev = "CRITICAL" if sev == "ERROR" else ("HIGH" if sev == "WARNING" else "MEDIUM")
                    findings.append(
                        {
                            "engine": "semgrep",
                            "rule_id": res.get("check_id", "SEMGREP"),
                            "severity": mapped_sev,
                            "file": str(res.get("path", "")).replace("\\", "/"),
                            "line": int(res.get("start", {}).get("line", 0) or 0),
                            "message": res.get("extra", {}).get("message", ""),
                        }
                    )
            except json.JSONDecodeError:
                pass

    return findings, executed


def run_security_oracle(
    repo_path: str,
    diff_only: bool = False,
    base_ref: str = "HEAD",
    include_external: bool = True,
) -> dict[str, Any]:
    """Run deterministic built-in AST/JS/secret oracle + optional external SAST scanners."""
    repo = Path(repo_path).resolve()
    if not repo.is_dir():
        return {"error": f"Repository directory not found: {repo}"}

    targets: list[Path]
    if diff_only:
        changed = _get_changed_files(repo, base_ref)
        targets = changed if changed is not None else _iter_repo_files(repo)
    else:
        targets = _iter_repo_files(repo)

    raw_findings: list[dict[str, Any]] = []
    scanned_files = 0

    for fpath in targets:
        if any(part in IGNORE_DIRS for part in fpath.parts):
            continue
        if fpath.name.startswith(".env") and fpath.name not in {".env.example", ".env.template", ".env.sample"}:
            continue
        try:
            text = fpath.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue

        scanned_files += 1
        rel = fpath.relative_to(repo).as_posix()
        raw_findings.extend(scan_secrets_in_text(text, rel))

        ext = fpath.suffix.lower()
        if ext in PY_EXTENSIONS:
            raw_findings.extend(scan_python_ast(text, rel))
        elif ext in JS_EXTENSIONS:
            raw_findings.extend(scan_js_ts(text, rel))

    # Check tracked .env files
    c, ls_env, _ = run_cmd(["git", "ls-files", ".env*"], repo)
    if c == 0 and ls_env:
        for line in ls_env.splitlines():
            name = Path(line.strip()).name
            if name and name not in {".env.example", ".env.template", ".env.sample"}:
                raw_findings.append(
                    {
                        "engine": "dev-agent-git",
                        "rule_id": "GIT-TRACKED-ENV",
                        "severity": "CRITICAL",
                        "file": line.strip(),
                        "line": 1,
                        "message": "Tracked .env file may expose secrets in repository history.",
                    }
                )

    external_used: list[str] = []
    if include_external and not diff_only:
        ext_findings, external_used = _run_optional_external_scanners(repo)
        raw_findings.extend(ext_findings)

    # Deduplicate by (file, line, rule_id)
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[str, int, str]] = set()
    for f in raw_findings:
        key = (f["file"], int(f.get("line", 0)), f["rule_id"])
        if key not in seen:
            seen.add(key)
            deduped.append(f)

    severity_counts = {"CRITICAL": 0, "HIGH": 0, "MEDIUM": 0, "LOW": 0}
    for f in deduped:
        sev = f.get("severity", "MEDIUM").upper()
        severity_counts[sev] = severity_counts.get(sev, 0) + 1

    blockers = severity_counts["CRITICAL"] + severity_counts["HIGH"]
    return {
        "repo": str(repo),
        "diff_only": diff_only,
        "scanned_files": scanned_files,
        "engines_used": ["dev-agent-ast", "dev-agent-js", "dev-agent-secrets", *external_used],
        "available_external_scanners": detect_available_scanners(),
        "total_findings": len(deduped),
        "severity_counts": severity_counts,
        "gate_passed": blockers == 0,
        "findings": deduped,
    }


def _snapshot_path_for(repo: Path, snapshot_root: Path | None = None) -> Path:
    root = snapshot_root or SNAPSHOT_ROOT
    root.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(str(repo.resolve()).lower().encode("utf-8")).hexdigest()[:16]
    return root / f"{digest}.json"


def check_monotonicity_snapshot(
    repo_path: str,
    action: str,
    tests_passed: int,
    tests_failed: int,
    security_findings: int,
    critical_findings: int,
    label: str = "",
    snapshot_root: Path | None = None,
) -> dict[str, Any]:
    """Implement SCAFFOLD-CEGIS safety & test monotonicity tracking across refinement rounds."""
    repo = Path(repo_path).resolve()
    snap_file = _snapshot_path_for(repo, snapshot_root)

    state: dict[str, Any] = {"repo": str(repo), "best_snapshot": None, "history": []}
    if snap_file.is_file():
        try:
            state = json.loads(snap_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass

    current = {
        "tests_passed": int(tests_passed),
        "tests_failed": int(tests_failed),
        "security_findings": int(security_findings),
        "critical_findings": int(critical_findings),
        "label": label,
        "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(),
    }

    best = state.get("best_snapshot")
    regressions: list[str] = []
    if best is not None:
        if current["tests_passed"] < best["tests_passed"]:
            regressions.append(f"tests_passed dropped ({best['tests_passed']} -> {current['tests_passed']})")
        if current["tests_failed"] > best["tests_failed"]:
            regressions.append(f"tests_failed increased ({best['tests_failed']} -> {current['tests_failed']})")
        if current["critical_findings"] > best["critical_findings"]:
            regressions.append(f"critical_findings increased ({best['critical_findings']} -> {current['critical_findings']})")
        if current["security_findings"] > best["security_findings"]:
            regressions.append(f"security_findings increased ({best['security_findings']} -> {current['security_findings']})")

    act = action.lower().strip()
    if act not in {"record", "verify"}:
        return {"error": f"Invalid action '{action}'. Use 'record' or 'verify'."}

    if act == "verify":
        verdict = "REGRESSION_REJECTED" if regressions else "MONOTONIC_PASS"
        return {
            "verdict": verdict,
            "monotonic_ok": len(regressions) == 0,
            "regressions": regressions,
            "current": current,
            "best_snapshot": best,
            "snapshot_file": str(snap_file),
        }

    # action == "record"
    promoted = False
    if best is None or not regressions:
        state["best_snapshot"] = current
        promoted = True
    state.setdefault("history", []).append({**current, "promoted_to_best": promoted, "regressions": regressions})
    snap_file.write_text(json.dumps(state, indent=2), encoding="utf-8")

    return {
        "verdict": "REGRESSION_REJECTED" if regressions else "MONOTONIC_RECORDED",
        "monotonic_ok": len(regressions) == 0,
        "promoted_to_best": promoted,
        "regressions": regressions,
        "current": current,
        "best_snapshot": state["best_snapshot"],
        "snapshot_file": str(snap_file),
    }


def check_business_logic_surface(repo_path: str, base_ref: str = "HEAD") -> dict[str, Any]:
    """Detect high-risk auth/payment/ledger/migration/contract code requiring Red-Team escalation."""
    repo = Path(repo_path).resolve()
    if not repo.is_dir():
        return {"error": f"Repository directory not found: {repo}"}

    changed = _get_changed_files(repo, base_ref)
    targets = changed if changed else _iter_repo_files(repo)

    matched_domains: dict[str, list[str]] = {}
    invariants: list[str] = []
    seen_inv: set[str] = set()

    for fpath in targets:
        if any(part in IGNORE_DIRS for part in fpath.parts):
            continue
        if fpath.suffix.lower() not in CODE_SURFACE_EXTENSIONS:
            continue
        rel = fpath.relative_to(repo).as_posix()
        try:
            text = fpath.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        corpus = f"{rel}\n{text[:32768]}"
        for domain, cfg in RISK_SURFACE_RULES.items():
            if cfg["patterns"].search(corpus):
                matched_domains.setdefault(domain, [])
                if rel not in matched_domains[domain]:
                    matched_domains[domain].append(rel)
                for inv in cfg["invariants"]:
                    if inv not in seen_inv:
                        seen_inv.add(inv)
                        invariants.append(inv)

    escalate = bool(matched_domains)
    return {
        "repo": str(repo),
        "risk_tier": "HIGH" if escalate else "STANDARD",
        "escalate_red_team": escalate,
        "matched_domains": matched_domains,
        "recommended_invariants": invariants,
    }
