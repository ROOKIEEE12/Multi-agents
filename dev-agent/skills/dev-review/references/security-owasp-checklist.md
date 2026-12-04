# Security & OWASP Code Review Checklist

Use during `dev-review` (Gate 3) when auditing diffs and PRs.

## 1. Access Control & Auth
- [ ] Every protected endpoint verifies both session/token validity AND resource ownership/tenant isolation (prevents IDOR / BOLA).
- [ ] Admin/internal endpoints enforce role/scope checks server-side (never trust client-sent `role` or `userId`).
- [ ] Auth tokens/cookies use `HttpOnly`, `Secure`, `SameSite=Lax/Strict`, and short expiry with proper refresh rotation.

## 2. Injection & Input Validation
- [ ] All SQL queries use parameterized bindings or safe ORM builders (no f-strings or template literals inside SQL).
- [ ] Shell commands avoid `shell=True` / string interpolation with user input; pass argument arrays instead.
- [ ] User-supplied HTML/Markdown is sanitized before rendering; avoid `dangerouslySetInnerHTML` / `v-html` on untrusted data.
- [ ] Outbound `fetch`/HTTP calls accepting user URLs validate host/scheme and block private IP ranges (SSRF protection).

## 3. Secrets, Config & Data Exposure
- [ ] No hardcoded API keys, JWT secrets, DB passwords, or private keys in code, tests, or CI workflows.
- [ ] Public client env prefixes (`NEXT_PUBLIC_`, `VITE_`, `PUBLIC_`) contain zero sensitive keys.
- [ ] API responses select explicit safe columns (never return `passwordHash`, internal tokens, or raw stack traces in production).
- [ ] `.env` files are gitignored and never tracked.

## 4. Reliability & Abuse Prevention
- [ ] Rate limiting / payload size limits on auth, upload, and expensive AI/compute endpoints.
- [ ] File uploads validate MIME type, max size, and store with randomized keys outside executable paths.
- [ ] Multi-step state mutations run inside DB transactions; external webhooks verify cryptographic signatures.
