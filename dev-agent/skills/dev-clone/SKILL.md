---
name: dev-clone
description: >-
  Replicate any public reference website URL (layout, design system, typography,
  local fonts, downloaded images/videos, CSS/WAAPI/GSAP scroll animations, and
  interactive mechanics) with high visual fidelity using Playwright/CDP extraction,
  Shared-VS DOM geometry checks, and pixelmatch render-compare-refine loops.
  Triggers on "clone this website", "same website", "replicate this UI",
  "copy layout from link", or "build ditto same site as <url>".
---

# Website Replication & High-Fidelity Clone (`dev-clone` v2.0)

Turn any accessible public URL into a clean, responsive, security-hardened web application matching the target site's visual structure, typography, local `@font-face` fonts, media assets, and scroll/CSS/GSAP animations—verified through automated `Shared-VS` DOM geometry and `pixelmatch` visual-diff loops.

## Guardrails (Mandatory)

1. **Respect Access, SSRF & Anti-Bot Gates:** Never bypass CAPTCHAs, Cloudflare Turnstile, login walls, paywalls, or DRM (`Widevine`/`FairPlay`) video streams. `clone_extract.mjs` blocks private/loopback/metadata SSRF IPs automatically and halts cleanly if `blocked: true`. If gated, stop and ask the user for unlocked exports/screenshots.
2. **Explicit Asset Ownership Mode (`--mode`):**
   - `--mode clean-room` *(default for third-party reference URLs)*: Replicates layout, design tokens, font hierarchy, and motion choreography faithfully while replacing copyrighted brand trademarks, photos, and videos with clean local assets.
   - `--mode mirror` *(only when user owns the site, has explicit authorization, or builds a local private prototype)*: Downloads `.woff2`/`.ttf` fonts, images, SVGs, `.mp4`/`.webm` videos, and Lottie JSON locally under `assets/` and wires them into the clone.
3. **Zero Scraped Security Sinks:** Never emit `dangerouslySetInnerHTML`, `.innerHTML`, `eval`, unpinned external `<script>` tags, or `http://` links.
4. **No Contact-Sheet Compression:** Always inspect full-resolution keyframe screenshots (`screenshots/desktop_scroll_*.png` and `diffs/*.png`) rather than downscaled tiled contact sheets.

---

## Setup (One-Time Per Machine)

Before running `clone_extract.mjs` or `clone_verify.mjs` for the first time, install the verified Node tooling inside `skills/dev-clone/scripts/` (all packages pre-cleared via `verify_packages_supply_chain`):
```bash
cd "$HOME/.gemini/config/plugins/dev-agent/skills/dev-clone/scripts"
npm install
npx playwright install chromium
```

---

## 5-Phase High-Fidelity Clone Workflow

### Phase 1: Playwright + CDP Recon & Extraction
Run `clone_extract.mjs` against the reference URL (never guess styles from `curl` or a single static screenshot; on Windows, run Playwright commands with `BypassSandbox: true` if Chromium reports `ERR_NETWORK_ACCESS_DENIED`):
```bash
node "$HOME/.gemini/config/plugins/dev-agent/skills/dev-clone/scripts/clone_extract.mjs" "<TARGET_URL>" --out ./clone-recon --mode <clean-room|mirror>
```
This captures:
- `design-tokens.json` & `theme-tokens.css`: Exact computed palette, CSS `:root` variables, typography scales, radii, shadows, and `@font-face` declarations (rewritten to local font paths).
- `asset-manifest.json` + `assets/`: Downloaded fonts, stylesheets, images, SVGs, `.mp4`/`.webm` videos, Lottie JSON (in `mirror` mode), plus detected `.m3u8` non-DRM stream URLs.
- `motion-telemetry.json`: `document.getAnimations()` (WAAPI/CSS keyframes & easing), CDP `Animation` events, `window.gsap`/`ScrollTrigger` specs when exposed, and scroll-sweep (`0%, 25%, 50%, 75%, 100%`) element transform/opacity snapshots.
- `shared-vs-target.json` & `screenshots/`: Canonical layout/style nodes and full-resolution Desktop (`1440×900`) + Mobile (`390×844`) keyframe PNGs.

Also invoke the **`browser`** subagent when complex user-triggered interactions (dropdown tabs, billing toggles, modals, mega-menus) need pre/post state inspection.

### Phase 2: Gate 1 Clone Blueprint (`dev-plan`)
Present a concise Clone Blueprint and get user confirmation before coding:
- Target stack (`Next.js + Tailwind v4 + GSAP/Lenis` default, or `Vanilla HTML/CSS/JS` when requested)
- Asset Mode confirmation (`clean-room` vs `mirror`) and package checks (`verify_packages_supply_chain` before installing `gsap` / `lenis` in target workspace)
- Exact section-by-section map (`Navbar -> Hero -> ... -> Footer`) and animation choreography plan (consult [animation-patterns.md](./references/animation-patterns.md))

### Phase 3: Token-First Vertical Build (`dev-build`)
1. **Tokens & Fonts First:** Apply `theme-tokens.css` variables and bind local `@font-face` `.woff2` files first so typography never falls back to system fonts.
2. **Modular Sections & Local Media:** Build semantic sections (`<nav>`, `<main>`, `<section>`, `<footer>`) with local mirrored assets (in `mirror` mode) or clean components/SVGs (in `clean-room` mode). Use JSX bindings / `.textContent` only.
3. **Scroll & Animation Choreography:** Reconstruct CSS transitions/keyframes, `GSAP + ScrollTrigger`, and `Lenis` ticker sync using `motion-telemetry.json` and [animation-patterns.md](./references/animation-patterns.md).

### Phase 4: Multi-Viewport & Scroll-Depth Render-Compare-Refine Loop
Start the local app (`BypassSandbox: true` when previewed live) and run `clone_verify.mjs`:
```bash
node "$HOME/.gemini/config/plugins/dev-agent/skills/dev-clone/scripts/clone_verify.mjs" --ref-dir ./clone-recon --clone-url http://localhost:3000 --out ./clone-verify --max-mismatch 0.02
```
Inspect `verify-report.json`, full-resolution `clone_screenshots/*.png`, and red `diffs/*.png` overlays across Desktop (`1440×900` across `0%, 25%, 50%, 75%, 100%` scroll) and Mobile (`390×844`):
- Fix every `SHARED_VS_DRIFT` (font size/weight, color, bounding-box delta), `UNLOADED_FONTS`, `BROKEN_IMAGES`, `HORIZONTAL_OVERFLOW`, and `consoleErrors`.
- Iterate up to 3–5 focused refinement rounds until `passed === true` (`mismatchRatio <= threshold`).

### Phase 5: Gate 3 Security Firewall (`dev-review`)
Run `python "$HOME/.gemini/config/plugins/dev-agent/scripts/security_firewall.py" . --diff-only` (or MCP `run_security_oracle`) before wrapping up to guarantee zero XSS sinks, zero unpinned CDN scripts, and zero leaked secrets.
