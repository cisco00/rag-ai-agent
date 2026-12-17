# Changelog

All notable changes to Vantage AI will be documented in this file.

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/).

---

## [2.7.0] — 2026-12-17

### Added
- **Business Hub** — shared business definitions, saved segments, goals with daily checks, decision log, what-if planner and data-health report. Forms use table dropdowns and plain English; Vela writes and tests the SQL.
- **Verified answers** — mark an answer as verified; repeated questions reuse it until definitions change.
- **Row-level data access** enforced in the database layer for AI queries.
- **Personal-data masking** before data reaches the AI provider.
- **Company header** (name, address, contact) on PDF and PowerPoint exports.
- **Sidebar regrouped** by task (Start here, Home, Ask & Explore, Monitor & Decide, Data, More tools, Settings & Admin).
- **Desktop app renamed to Vela.**

### Changed
- Business Hub queries stop after 30 seconds (`KB_QUERY_TIMEOUT_S`); a goal that times out shows "Cannot check" and the others still run.
- Investigations run with the starting user's row-level rules, and users under data rules can only open their own investigations.
- Tables and columns with spaces or capitals now work in the Business Hub.
- Uploaded files are saved to the Vela platform store by default; saving to a connected database needs explicit consent (enforced on the server).
- Large tables are capped for analysis (`MAX_ANALYSIS_ROWS`, default 500,000); forecasts use the most recent data.
- Model fallback also covers overload errors and other providers.

### Fixed
- Database errors were reported as a generic internal error; the real, friendly message now comes through.
- Investigation status polling used an undefined variable and always failed.
- Desktop bundle now includes sqlglot dialects.
- Stale-chunk crash after a redeploy (auto-reload once).

---

## [2.6.0] — 2026-07-30

### Added
- **On-Premise Deployment** — Production-ready Docker Compose stack with Traefik reverse proxy, automatic TLS (Let's Encrypt), and one-command bootstrap (`bash setup.sh`)
- **AWS Cloud Deployment** — Modular Terraform configuration (VPC, ECS Fargate, RDS, Secrets Manager, CloudWatch)
- **Automated Update Script** (`infra/on-prem/update.sh`) — Pre-flight checks, automatic database backup, safe rollback on failure, and health verification
- **Version Tracking** — `VERSION` file as single source of truth; version exposed in `/` health endpoint and startup logs
- **CHANGELOG.md** — This file; tracks all release changes for self-hosted customers
- **Multi-provider LLM Support** — OpenAI, Azure OpenAI, Anthropic, Google Gemini, HuggingFace (configurable via `.env`)
- **Opt-in Monitoring Stack** — Prometheus, Grafana, and Node Exporter via `--profile monitoring`

### Fixed
- Backend Docker container now runs database migrations (Alembic) on startup — previously skipped in production Docker deployments

### Changed
- PRD updated to v2.6 with Feature #23 (On-Premise & Cloud Deployment)
- Backend `/` endpoint now reads version from `VERSION` file instead of hardcoded string

---

## [2.5.0] — 2026-04-01

### Added
- CRM Integration Suite (HubSpot & Salesforce) with OAuth provisioning
- Alerts Manager with threshold-based rules, cooldowns, and webhook/email notifications
- Dashboards (Pinned Boards) with publish/unpublish sharing
- Data Profiler with per-column statistics and null-rate analysis
- Scheduled Reports with configurable frequency
- White-labeling & Custom Branding
- External REST API Data Ingestion
- Context-Aware Organizational Learning (feedback loop)
- AI Transparency & Thinking Process logs
- Remote Database Auto-Provisioning
- Langfuse Observability & Monitoring
- Real-time Data Streaming (WebSocket + HTTP polling fallback)
- Advanced Analytics (Holt-Winters forecasting, Isolation Forest anomaly detection, correlation matrix)
- Report Export (PDF, PPTX) and shareable links
