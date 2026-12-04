# Architecture & Design Checklist

Use during `dev-plan` before locking in an Engineering Plan.

## 1. Full-Stack & Frontend (React / Next.js)
- **Server vs Client Boundaries**: Keep DB clients, secrets, and heavy data fetching in Server Components / server routes. Only mark interactive leaf components `'use client'`.
- **Rendering Strategy**: Choose SSR, SSG, ISR, or CSR explicitly based on data freshness and auth requirements.
- **State & Caching**: Separate server state (TanStack Query / RSC fetch + revalidate) from local UI state; define cache invalidation keys upfront.
- **UX States**: Account for loading skeletons, empty states, validation errors, network failures, and responsive/mobile layouts.

## 2. Backend & APIs (Node.js / Python)
- **Contract First**: Define request/response schemas (Zod / Pydantic), pagination shape (cursor vs offset), and canonical error format (`code`, `message`, `details`).
- **AuthN & AuthZ**: Verify *authentication* (who is calling) and *authorization* (ownership/role check on the target resource) on every non-public route.
- **Idempotency & Concurrency**: Use idempotency keys for payment/webhook/create retries; use DB transactions or optimistic locking for concurrent balance/inventory updates.
- **External Calls**: Enforce explicit timeouts, bounded retries with backoff, and circuit-breaking/fallbacks.

## 3. Database & Migrations (SQL / Postgres / SQLite)
- **Schema Design**: Primary keys, foreign keys with explicit `ON DELETE` behavior, `NOT NULL` defaults, and `CHECK` constraints for invariants.
- **Indexes**: Add composite indexes matching actual `WHERE` + `ORDER BY` query patterns; avoid unindexed foreign keys on large tables.
- **Safe Migrations**: For zero-downtime deploys, use expand-and-contract (add nullable/default column -> backfill -> deploy code -> drop old column in later release).

## 4. Scalability & Observability
- Structured JSON logging (request ID, user/tenant ID, latency, error code — zero PII/secrets).
- Healthcheck endpoint (`/health` or `/api/health`) verifying DB/dependency readiness separately from liveness.
