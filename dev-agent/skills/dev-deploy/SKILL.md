---
name: dev-deploy
description: >-
  Use this skill when containerizing, setting up CI/CD pipelines, preparing a
  release, or deploying to staging/production (Docker, GitHub Actions, Vercel,
  Cloudflare Workers/Pages). Triggers on "deploy", "CI/CD", "GitHub Actions",
  "Dockerfile", "docker-compose", "Vercel", "Cloudflare", "release", "rollback".
---

# CI/CD & Production Deployment (Gate 4)

Prepare reproducible, secure builds and execute safe deployments with
pre-flight checks, environment verification, and explicit rollback plans.

## Procedure

### 1. Pre-Flight Readiness Audit
1. Run `python "$HOME/.gemini/config/plugins/dev-agent/scripts/preflight_check.py" .` to verify stack detection, existing CI/Docker files, and zero secret leaks.
2. Confirm `git status` is clean (or review pending changes) and run full **lint + typecheck + test + production build** locally.
3. Verify `.env.example` lists every required env var without real secrets, and confirm `.gitignore` / `.dockerignore` exclude `.env*`, `node_modules`, `.venv`, and build caches.
4. If DB migrations exist, verify migration order and backward compatibility before deploying new app code.

### 2. Author or Validate Target Configs
Use [deploy-templates.md](./references/deploy-templates.md) for production-hardened patterns:
- **Docker / Compose**: Multi-stage build, pinned base image tag, non-root `USER`, `.dockerignore`, `HEALTHCHECK`, no build-time secrets baked into layers.
- **GitHub Actions**: Separate `ci.yml` (PR checks: lint, typecheck, test, build) and `deploy.yml` (environment protection, least-privilege `permissions:`, concurrency cancel/queue, pinned actions).
- **Vercel**: Verify `vercel.json` / build command / Node version, Preview vs Production env var separation, and `NEXT_PUBLIC_` safety.
- **Cloudflare (`wrangler.toml` / `wrangler.jsonc`)**: Verify `compatibility_date`, Node compat flags if needed, D1/KV/R2 bindings, and secret bindings via `wrangler secret put` (never plaintext in `wrangler.toml`).

### 3. Gate 4 Confirmation (Mandatory Before Live Deploy)
Present a **Deployment Brief** and wait for explicit user confirmation before executing any live deploy, push, or remote migration:
- **Target & Branch/Commit**: e.g., Vercel Production / Cloudflare Workers / Docker registry tag
- **Pre-Flight Status**: Lint, typecheck, tests, build, secret scan results
- **Required Env Vars / Secrets**: List names needed in target dashboard/CI (never print values)
- **Rollback Plan**: Exact command or step to revert (e.g., `vercel rollback`, `wrangler rollback`, previous Docker image tag)

### 4. Post-Deploy Smoke Verification
After user confirms and deploy runs:
1. Verify deployment URL / container `HEALTHCHECK` returns expected `200` status.
2. Check startup/runtime logs for errors or missing env var warnings.
3. Report deployed version/URL, verified checks, and rollback command.
