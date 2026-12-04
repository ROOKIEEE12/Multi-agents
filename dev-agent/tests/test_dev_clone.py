"""Verification suite for dev-clone v2.0 security guards, extraction, and visual verification."""

from __future__ import annotations

import functools
import http.server
import json
import socketserver
import subprocess
import sys
import threading
from pathlib import Path

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PLUGIN_ROOT / "scripts"
CLONE_SCRIPTS_DIR = PLUGIN_ROOT / "skills" / "dev-clone" / "scripts"

sys.path.insert(0, str(SCRIPTS_DIR))
import firewall_core as fc  # noqa: E402


def _run_node_eval(js_code: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["node", "--input-type=module", "-e", js_code],
        cwd=str(cwd or CLONE_SCRIPTS_DIR),
        capture_output=True,
        text=True,
        timeout=20,
    )


def test_clone_security_ssrf_and_traversal_guards(tmp_path: Path) -> None:
    sec_uri = (CLONE_SCRIPTS_DIR / "clone_security.mjs").as_uri()
    out_dir_js = json.dumps(str(tmp_path))
    script = f"""
import assert from 'node:assert/strict';
import path from 'node:path';
import {{
  validateTargetUrl,
  isPrivateOrReservedIp,
  resolveSafeAssetPath,
  detectAntiBotChallenge,
}} from {json.dumps(sec_uri)};

// SSRF protocol & private IP blocks
for (const bad of [
  'file:///etc/passwd',
  'javascript:alert(1)',
  'http://127.0.0.1:8080',
  'http://localhost:3000',
  'http://169.254.169.254/latest/meta-data/',
  'http://10.0.0.5/admin',
  'http://192.168.1.10',
  'http://[::1]:8000',
  'http://internal.service.local',
]) {{
  assert.equal(validateTargetUrl(bad).ok, false, `Expected SSRF block for ${{bad}}`);
}}

assert.equal(validateTargetUrl('https://example.com/page').ok, true);
assert.equal(validateTargetUrl('http://127.0.0.1:4321', {{ allowLocalTest: true }}).ok, true);
assert.equal(isPrivateOrReservedIp('::ffff:127.0.0.1'), true);
assert.equal(isPrivateOrReservedIp('::127.0.0.1'), true);
assert.equal(isPrivateOrReservedIp('::7f00:1'), true);
assert.equal(isPrivateOrReservedIp('64:ff9b::1'), true);
assert.equal(isPrivateOrReservedIp('100::1'), true);
assert.equal(isPrivateOrReservedIp('fec0::1'), true);
assert.equal(isPrivateOrReservedIp('8.8.8.8'), false);

// Anti-path-traversal asset naming
const outDir = {out_dir_js};
const safe = resolveSafeAssetPath(outDir, 'images', 'https://evil.com/../../../../etc/passwd?x=1', '.png');
const assetsRoot = path.resolve(outDir, 'assets');
assert.equal(safe.absolutePath.startsWith(assetsRoot + path.sep), true);
assert.equal(safe.relativePath.startsWith('assets/images/'), true);

// Anti-bot challenge detection
assert.equal(detectAntiBotChallenge({{ status: 403, title: 'Just a moment...', htmlSnippet: '<div class="cf-turnstile"></div>' }}).blocked, true);
assert.equal(detectAntiBotChallenge({{ status: 200, title: 'Acme', htmlSnippet: '<h1>Hello</h1>' }}).blocked, false);
console.log('SECURITY_GUARDS_OK');
"""
    res = _run_node_eval(script)
    assert res.returncode == 0, f"stderr: {res.stderr}\nstdout: {res.stdout}"
    assert "SECURITY_GUARDS_OK" in res.stdout


def test_dev_clone_scripts_pass_security_oracle() -> None:
    res = fc.run_security_oracle(str(PLUGIN_ROOT), include_external=False)
    assert res["gate_passed"] is True, f"Security findings: {res['findings']}"
    assert res["total_findings"] == 0


def test_clone_extract_and_verify_end_to_end(tmp_path: Path) -> None:
    if not (CLONE_SCRIPTS_DIR / "node_modules" / "playwright").exists():
        pytest.fail("Playwright dependencies not installed in skills/dev-clone/scripts/node_modules")

    site_dir = tmp_path / "site"
    site_dir.mkdir()
    (site_dir / "styles.css").write_text(
        """
:root {
  --brand-accent: rgb(37, 99, 235);
  --surface-bg: rgb(15, 23, 42);
}
@keyframes floatPulse {
  0% { transform: translateY(0px); opacity: 0.95; }
  50% { transform: translateY(-6px); opacity: 1; }
  100% { transform: translateY(0px); opacity: 0.95; }
}
body {
  margin: 0;
  font-family: system-ui, -apple-system, sans-serif;
  background: var(--surface-bg);
  color: rgb(248, 250, 252);
}
.hero {
  min-height: 1100px;
  padding: 64px;
}
.badge {
  display: inline-block;
  padding: 8px 16px;
  border-radius: 999px;
  background: var(--brand-accent);
  animation: floatPulse 2s ease-in-out infinite;
}
.footer-box {
  height: 500px;
  padding: 48px;
  background: rgb(30, 41, 59);
}
""".strip(),
        encoding="utf-8",
    )
    (site_dir / "hero.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="120" viewBox="0 0 120 120">'
        '<rect width="120" height="120" rx="24" fill="#2563eb"/>'
        '<circle cx="60" cy="60" r="32" fill="#ffffff"/></svg>',
        encoding="utf-8",
    )
    (site_dir / "index.html").write_text(
        """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Clone Fixture</title>
  <link rel="stylesheet" href="./styles.css" />
</head>
<body>
  <section class="hero">
    <span class="badge">v2.0 Ready</span>
    <h1>Deterministic Web Replication</h1>
    <img src="./hero.svg" alt="Hero mark" width="120" height="120" />
  </section>
  <section class="footer-box">
    <p>Bottom anchor block</p>
  </section>
</body>
</html>""",
        encoding="utf-8",
    )
    (site_dir / "broken.html").write_text(
        """<!doctype html>
<html lang="en">
<head><meta charset="utf-8" /><title>Broken Clone</title></head>
<body style="margin:0;background:#ffffff;color:#000000;">
  <h1>Different Layout</h1>
  <img src="./does-not-exist.png" alt="Broken" />
</body>
</html>""",
        encoding="utf-8",
    )

    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(site_dir))

    class QuietHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(site_dir), **kwargs)

        def log_message(self, format, *args):  # noqa: A002
            return

    del handler
    httpd = socketserver.TCPServer(("127.0.0.1", 0), QuietHandler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    try:
        recon_dir = tmp_path / "recon"
        extract_res = subprocess.run(
            [
                "node",
                str(CLONE_SCRIPTS_DIR / "clone_extract.mjs"),
                f"http://127.0.0.1:{port}/index.html",
                "--out",
                str(recon_dir),
                "--mode",
                "mirror",
                "--allow-local-test",
                "--scroll-steps",
                "0,50,100",
            ],
            cwd=str(CLONE_SCRIPTS_DIR),
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert extract_res.returncode == 0, f"extract failed: {extract_res.stderr}\n{extract_res.stdout}"

        manifest = json.loads((recon_dir / "asset-manifest.json").read_text(encoding="utf-8"))
        tokens = json.loads((recon_dir / "design-tokens.json").read_text(encoding="utf-8"))
        motion = json.loads((recon_dir / "motion-telemetry.json").read_text(encoding="utf-8"))

        assert manifest["blocked"] is False
        assert manifest["mirroredCount"] >= 2
        assert "--brand-accent" in tokens["cssVariables"]
        assert motion["runtime"]["waapiCount"] >= 1
        assert len(motion["scrollSnapshots"]) == 3
        assert (recon_dir / "screenshots" / "desktop_scroll_0.png").is_file()
        assert (recon_dir / "theme-tokens.css").is_file()

        verify_pass_dir = tmp_path / "verify_pass"
        pass_res = subprocess.run(
            [
                "node",
                str(CLONE_SCRIPTS_DIR / "clone_verify.mjs"),
                "--ref-dir",
                str(recon_dir),
                "--clone-url",
                f"http://127.0.0.1:{port}/index.html",
                "--out",
                str(verify_pass_dir),
                "--max-mismatch",
                "0.05",
            ],
            cwd=str(CLONE_SCRIPTS_DIR),
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert pass_res.returncode == 0, f"verify_pass failed: {pass_res.stderr}\n{pass_res.stdout}"
        pass_report = json.loads((verify_pass_dir / "verify-report.json").read_text(encoding="utf-8"))
        assert pass_report["passed"] is True

        verify_fail_dir = tmp_path / "verify_fail"
        fail_res = subprocess.run(
            [
                "node",
                str(CLONE_SCRIPTS_DIR / "clone_verify.mjs"),
                "--ref-dir",
                str(recon_dir),
                "--clone-url",
                f"http://127.0.0.1:{port}/broken.html",
                "--out",
                str(verify_fail_dir),
                "--max-mismatch",
                "0.02",
            ],
            cwd=str(CLONE_SCRIPTS_DIR),
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert fail_res.returncode == 4, f"expected exit 4, got {fail_res.returncode}: {fail_res.stdout}"
        fail_report = json.loads((verify_fail_dir / "verify-report.json").read_text(encoding="utf-8"))
        assert fail_report["passed"] is False
        issue_types = {i["type"] for i in fail_report["sharedVsIssues"]}
        assert "BROKEN_IMAGES" in issue_types

        # Verify SSRF metadata URL is rejected by clone_verify.mjs too
        ssrf_verify = subprocess.run(
            [
                "node",
                str(CLONE_SCRIPTS_DIR / "clone_verify.mjs"),
                "--ref-dir",
                str(recon_dir),
                "--clone-url",
                "http://169.254.169.254/latest/meta-data/",
                "--out",
                str(tmp_path / "verify_ssrf"),
            ],
            cwd=str(CLONE_SCRIPTS_DIR),
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert ssrf_verify.returncode == 2

        # Verify redirect/subresource SSRF to metadata/private IP is aborted
        (site_dir / "ssrf_sub.html").write_text(
            '<!doctype html><html><head>'
            '<link rel="stylesheet" href="http://169.254.169.254/secret.css">'
            '</head><body><img src="http://10.0.0.5/leak.png"><h1>OK</h1></body></html>',
            encoding="utf-8",
        )
        ssrf_sub_dir = tmp_path / "recon_ssrf_sub"
        sub_res = subprocess.run(
            [
                "node",
                str(CLONE_SCRIPTS_DIR / "clone_extract.mjs"),
                f"http://127.0.0.1:{port}/ssrf_sub.html",
                "--out",
                str(ssrf_sub_dir),
                "--mode",
                "mirror",
                "--allow-local-test",
                "--scroll-steps",
                "0",
            ],
            cwd=str(CLONE_SCRIPTS_DIR),
            capture_output=True,
            text=True,
            timeout=45,
        )
        assert sub_res.returncode == 0
        sub_manifest = json.loads((ssrf_sub_dir / "asset-manifest.json").read_text(encoding="utf-8"))
        captured_urls = [a["originalUrl"] for a in sub_manifest["assets"]]
        assert not any("169.254.169.254" in u or "10.0.0.5" in u for u in captured_urls)
    finally:
        httpd.shutdown()
        httpd.server_close()
