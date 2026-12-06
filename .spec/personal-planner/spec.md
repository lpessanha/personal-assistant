# Personal Time-Blocking & Auto-Scheduling Planner — Specification

## 1. Problem Statement

Balancing fixed home-office hours with flexible personal commitments (skill studies, percussion practice, and domestic chores) requires manual daily re-planning whenever work or errands shift; without automated slot packing and timely phone reminders, high-priority personal blocks are skipped or forgotten, costing several hours of missed weekly practice and unfinished household tasks.

---

## 2. Vertical Slices

1. **Slice 1 — Today Fixed-Block Timeline *(Delivered)***
   View today's materialized fixed commitments on a mobile-first timeline and toggle each block between `scheduled`, `done`, and `skipped` with persistent state.
2. **Slice 2 — Migration Baseline, Fixed-Block & Task Management, and Auto-Scheduler**
   Establish versioned schema migrations, create/edit/deactivate fixed blocks and flexible tasks in the UI, and run one-tap "Auto-Schedule Day" to pack pending tasks into free windows around fixed, `done`, and `skipped` blocks from the current time onward.
3. **Slice 3 — Push Notifications & Morning Briefing**
   Receive lock-screen push alerts before upcoming blocks start and a configurable daily morning summary, plus a setup page to verify notification delivery.
4. **Slice 4 — Calendar Subscription Feed**
   Subscribe to a live `.ics` feed from Apple Calendar so scheduled and completed blocks (with reminders) appear natively on the iPhone 15.
5. **Slice 5 — Siri Shortcuts API & Persistent Local Service**
   Query today's schedule, inspect the next block, add tasks, and complete the current block via voice using Apple Shortcuts, with the server running persistently on Mac login.

---

## 3. Acceptance Criteria (EARS)

### Schema & Fixed-Block / Task Management (Slice 2)
- The system SHALL manage all database schema creation and changes through versioned migrations rather than ad-hoc table creation.
- WHEN a user submits a new fixed block with `end_time` earlier than or equal to `start_time`, THEN the system SHALL reject the request with HTTP `400` and preserve existing data.
- WHEN a user submits a new task with `title` empty or `duration_minutes` outside `5` to `480`, THEN the system SHALL reject the request with HTTP `400`.
- WHEN a user creates a valid task, the system SHALL persist it with `status` set to `pending` and return HTTP `201` (API) or `303` redirect / updated list fragment (UI).
- WHEN a user deactivates or deletes a fixed block, the system SHALL prevent future materialization of that block while preserving historical `done` or `skipped` records.

### Hybrid Auto-Scheduler (Slice 2)
- WHEN "Auto-Schedule Day" is triggered for a target date, the system SHALL materialize active fixed blocks for that date and preserve all existing `fixed_block_id` blocks, `done` blocks, and `skipped` blocks.
- WHEN "Auto-Schedule Day" is triggered on the current date, the system SHALL remove only unstarted (`status = scheduled`) flexible blocks (`task_id IS NOT NULL`) starting at or after the current time and compute free windows from the current time (rounded up to the next 5-minute boundary) until `22:00` with a `5`-minute buffer between consecutive blocks.
- WHEN packing pending tasks into free windows, the system SHALL rank candidates by `priority` (`3` highest to `1` lowest), then earliest `due_date`, then remaining `daily_target_minutes` deficit for the task's category, preferring windows matching `preferred_window` (`morning` `06:00–12:00`, `afternoon` `12:00–18:00`, `evening` `18:00–22:00`).
- IF a pending task's `duration_minutes` does not fit in any remaining free window, THEN the system SHALL leave that task in `pending` status and report it as unscheduled overflow without overlapping any existing block.

### Push Notifications & Morning Briefing (Slice 3)
- WHILE the background scheduler is running, the system SHALL check every `60` seconds for `scheduled` blocks whose `start_dt` is within `NOTIFY_MINUTES_BEFORE` (default `10`) minutes and whose `notified_at` is null, and send one push notification per matching block.
- WHEN a block notification is delivered successfully, the system SHALL record `notified_at` on that block so duplicate alerts are never sent.
- IF the `ntfy` endpoint returns a non-`2xx` response or times out after `5` seconds, THEN the system SHALL log the failure, leave `notified_at` unset, and continue running without crashing the scheduler.
- WHEN the configured `MORNING_BRIEFING_TIME` (default `08:00` in `TIMEZONE`) is reached, the system SHALL send at most one summary notification per calendar date listing the count and times of today's scheduled blocks.
- WHEN a user triggers the test notification action on the setup page, the system SHALL send a test push notification and display delivery status (`200` on success, `502` on upstream failure).

### Calendar Subscription Feed (Slice 4)
- WHEN a client requests the calendar feed with a missing or invalid `token` query parameter, THEN the system SHALL return HTTP `401` with `{"detail": "Invalid or missing token"}`.
- WHEN a client requests the calendar feed with a valid `token`, the system SHALL return HTTP `200` with `Content-Type: text/calendar; charset=utf-8` containing `VEVENT` entries for blocks from yesterday through `+14` days whose `status` is `scheduled` or `done` (excluding `skipped` blocks), each with a `VALARM` set to `NOTIFY_MINUTES_BEFORE` minutes prior.

### Siri Shortcuts API (Slice 5)
- WHEN a client calls any Siri endpoint without a valid `Authorization: Bearer <API_TOKEN>` header, THEN the system SHALL return HTTP `401` with `{"detail": "Invalid or missing bearer token"}`.
- WHEN an authenticated client requests today's schedule or the next block, the system SHALL return HTTP `200` with structured block fields and a human-readable `spoken_summary` string.
- WHEN an authenticated client submits a new task via the Siri endpoint with valid fields, the system SHALL create the `pending` task, return HTTP `201` with `spoken_summary`, and make it available to the next auto-schedule run.
- WHEN an authenticated client requests completion of the current block, the system SHALL mark the active `scheduled` block (or the most recently started `scheduled` block for today) as `done` and return HTTP `200`; IF no eligible block exists, THEN it SHALL return HTTP `404` with a `spoken_summary` explaining no active block was found.

---

## 4. Technical Decisions

- **SQLite + in-process background scheduler — rejected Postgres + external Celery/Redis** because a single-user local Mac server needs zero external services and minimal memory footprint; requires running a single server worker to avoid duplicate notification ticks.
- **Alembic for all schema changes — rejected `create_all` auto-DDL** because project guidelines mandate versioned migrations and safe incremental evolution of `scheduledblock` and `task` tables.
- **Server-rendered HTML with HTMX + Tailwind CDN — rejected a separate SPA (React/Vite)** because zero frontend build tooling keeps iteration fast while delivering mobile-first PWA behavior on iPhone Safari.
- **Unauthenticated Web UI on home Wi-Fi + `API_TOKEN` on Siri and `.ics` endpoints — rejected full session auth on the Web UI** because the MVP runs exclusively on a trusted local network while API/feed endpoints require token isolation.
- **`ntfy.sh` over HTTPS with a high-entropy topic — rejected APNs or email** because APNs requires an Apple Developer account and native app signing, whereas `ntfy` delivers instant iOS lock-screen pushes via simple HTTP POST.
- **Query-parameter token on `.ics` feed — rejected Bearer header auth on `.ics`** because Apple Calendar's iOS Subscribed Calendar client does not support custom `Authorization` headers.

---

## 5. Data & Contracts

### Database Entities

| Entity | Columns & Types | Constraints & Relationships |
| :--- | :--- | :--- |
| `category` | `id` (int PK), `name` (text), `color` (text), `icon` (text), `daily_target_minutes` (int) | `name` unique & indexed |
| `fixedblock` | `id` (int PK), `title` (text), `category_id` (int FK), `day_of_week` (int nullable, `0–6`), `specific_date` (date nullable), `start_time` (time), `end_time` (time), `is_active` (bool) | FK `category_id -> category.id`; `end_time > start_time` |
| `task` | `id` (int PK), `title` (text), `category_id` (int FK), `duration_minutes` (int), `priority` (int, `1–3`), `due_date` (date nullable), `preferred_window` (text), `status` (text), `created_at` (datetime) | FK `category_id -> category.id`; `duration_minutes` in `5..480`; `preferred_window` in `{any, morning, afternoon, evening}`; `status` in `{pending, scheduled, done}` |
| `scheduledblock` | `id` (int PK), `schedule_date` (date), `title` (text), `category_id` (int FK), `fixed_block_id` (int FK nullable), `task_id` (int FK nullable), `start_dt` (datetime), `end_dt` (datetime), `status` (text), `notified_at` (datetime nullable) | FKs to `category.id`, `fixedblock.id`, `task.id`; `status` in `{scheduled, done, skipped}` |

### API & Web Contracts

- **Web UI Routes (HTML / HTMX):**
  - `GET /` → `200` Today timeline (materializes fixed blocks for today).
  - `POST /blocks/{block_id}/status` (form: `status` in `{scheduled, done, skipped}`) → `200` card fragment (HTMX) or `303` redirect; `400` invalid status; `404` missing block.
  - `POST /schedule/auto` (optional form: `schedule_date`) → `200` / `303` packs pending tasks for the day and reports any overflow count.
  - `GET /fixed`, `POST /fixed`, `POST /fixed/{id}/toggle` → `200` / `303` Fixed Block management (`400` on invalid time range, `404` if missing).
  - `GET /tasks`, `POST /tasks`, `POST /tasks/{id}/delete` → `200` / `303` Task Inbox management (`400` on invalid title/duration, `404` if missing).
  - `GET /setup`, `POST /setup/test-notification` → `200` setup instructions & test push (`502` if `ntfy` fails).
- **Calendar Feed:**
  - `GET /api/calendar.ics?token=<API_TOKEN>` → `200` `text/calendar` (`scheduled` & `done` blocks, yesterday through `+14` days); `401` `{"detail": "Invalid or missing token"}`.
- **Siri Shortcuts REST API (`Authorization: Bearer <API_TOKEN>`):**
  - `GET /api/siri/today` → `200` `{"date": "YYYY-MM-DD", "blocks": [...], "spoken_summary": "..."}`
  - `GET /api/siri/next` → `200` `{"block": {...} | null, "spoken_summary": "..."}`
  - `POST /api/siri/tasks` (`{"title": str, "category": str?, "duration_minutes": int?, "priority": int?, "preferred_window": str?}`) → `201` `{"task": {...}, "spoken_summary": "..."}`; `400` on validation error.
  - `POST /api/siri/complete-current` → `200` `{"block": {...}, "spoken_summary": "..."}`; `404` `{"detail": "No active block", "spoken_summary": "..."}`.
  - Missing/invalid Bearer token on any `/api/siri/*` route → `401` `{"detail": "Invalid or missing bearer token"}`.

---

## 6. Out of Scope

- **Recurring flexible tasks** (e.g., automatic daily/weekly task regeneration) — deferred to a post-MVP slice to keep Slice 2's scheduler focused and deterministic.
- **Web UI authentication** — deferred because the MVP serves only on trusted home Wi-Fi (`0.0.0.0:8000`).
- **Remote internet access (Tailscale / Cloudflare Tunnel)** — deferred; outbound `ntfy` alerts work anywhere, while LAN access covers home use.
- **Two-way Apple Calendar sync** — deferred; `.ics` subscription provides read-only calendar visibility without CalDAV server complexity.
- **Multi-user accounts & cloud hosting** — out of scope for a single-user self-hosted Mac planner.
