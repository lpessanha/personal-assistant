# Implementation Checks — Personal Planner

## Slice 1 — Today Fixed-Block Timeline *(Delivered)*
- [x] `GET /health` returns HTTP `200` with `{"status": "ok"}` | Proof: `pytest tests/test_slice1_timeline.py::test_health_endpoint`
- [x] `GET /` renders today's materialized fixed blocks, `POST /blocks/{block_id}/status` updates status (`done`, `skipped`, `scheduled`), and invalid status returns HTTP `400` | Proof: `pytest tests/test_slice1_timeline.py::test_today_view_and_status_toggle`

## Slice 2 — Migration Baseline, Fixed-Block & Task Management, and Auto-Scheduler
- [x] Alembic migrations upgrade an empty SQLite database to head (`category`, `fixedblock`, `task`, and `scheduledblock` with `task_id`) without `create_all` | Proof: `pytest tests/test_slice2_scheduler.py::test_alembic_migrations_upgrade_head`
- [ ] `GET /fixed` returns HTTP `200`, `POST /fixed` creates an active fixed block (`303`), and `end_time <= start_time` returns HTTP `400` | Proof: `pytest tests/test_slice2_scheduler.py::test_fixed_block_create_and_validation`
- [ ] `POST /fixed/{id}/toggle` deactivates a fixed block (`is_active=False`, `303`), prevents future materialization while preserving historical `done`/`skipped` blocks, and returns HTTP `404` when missing | Proof: `pytest tests/test_slice2_scheduler.py::test_fixed_block_toggle_preserves_history`
- [ ] `GET /tasks` returns HTTP `200`, `POST /tasks` creates a `pending` task (`303`), and empty `title` or `duration_minutes` outside `5..480` returns HTTP `400` | Proof: `pytest tests/test_slice2_scheduler.py::test_task_create_and_validation`
- [ ] `POST /tasks/{id}/delete` deletes an existing task (`303`) and returns HTTP `404` when missing | Proof: `pytest tests/test_slice2_scheduler.py::test_task_delete`
- [ ] `POST /schedule/auto` preserves `fixed_block_id`, `done`, and `skipped` blocks, removes only unstarted (`status = scheduled`) flexible blocks (`task_id IS NOT NULL`) at or after `now`, and packs pending tasks from `now` (rounded up to 5-minute boundary) until `22:00` with a `5`-minute buffer | Proof: `pytest tests/test_slice2_scheduler.py::test_auto_schedule_preserves_done_and_fixed_with_buffer`
- [ ] Auto-scheduler ranks pending tasks by `priority` (`3` highest to `1` lowest), earliest `due_date`, and category `daily_target_minutes` deficit, preferring `preferred_window` (`morning` `06:00–12:00`, `afternoon` `12:00–18:00`, `evening` `18:00–22:00`) | Proof: `pytest tests/test_slice2_scheduler.py::test_auto_schedule_ranking_and_preferred_window`
- [ ] Tasks whose `duration_minutes` exceed remaining free windows remain `pending` and are reported as unscheduled overflow without overlapping existing blocks | Proof: `pytest tests/test_slice2_scheduler.py::test_auto_schedule_overflow_remains_pending`

## Slice 3 — Push Notifications & Morning Briefing
- [ ] Pre-block notification check sends one `ntfy` POST for `scheduled` blocks starting within `NOTIFY_MINUTES_BEFORE` (`10` min) with `notified_at IS NULL`, records `notified_at` on success, and skips already-notified or `done`/`skipped` blocks | Proof: `pytest tests/test_slice3_notifier.py::test_pre_block_notification_and_idempotency`
- [ ] When `ntfy` returns a non-`2xx` status or times out after `5` seconds, `notified_at` remains `None` and the scheduler continues without crashing | Proof: `pytest tests/test_slice3_notifier.py::test_notification_failure_leaves_notified_at_unset`
- [ ] Morning briefing sends at most one summary notification per calendar date at `MORNING_BRIEFING_TIME` (`08:00` in `TIMEZONE`) listing today's scheduled block count and times | Proof: `pytest tests/test_slice3_notifier.py::test_morning_briefing_once_per_day`
- [ ] `GET /setup` returns HTTP `200`, and `POST /setup/test-notification` returns HTTP `200` on `ntfy` success or HTTP `502` on upstream failure | Proof: `pytest tests/test_slice3_notifier.py::test_setup_and_test_notification_endpoint`

## Slice 4 — Calendar Subscription Feed
- [ ] `GET /api/calendar.ics` with missing or invalid `token` query parameter returns HTTP `401` with `{"detail": "Invalid or missing token"}` | Proof: `pytest tests/test_slice4_calendar.py::test_calendar_feed_requires_valid_token`
- [ ] `GET /api/calendar.ics?token=<API_TOKEN>` returns HTTP `200` with `Content-Type: text/calendar; charset=utf-8`, containing `VEVENT`s for `scheduled` and `done` blocks (yesterday through `+14` days, excluding `skipped` blocks), each with a `VALARM` at `-NOTIFY_MINUTES_BEFORE` minutes | Proof: `pytest tests/test_slice4_calendar.py::test_calendar_feed_events_and_valarm`

## Slice 5 — Siri Shortcuts API & Persistent Local Service
- [ ] Any `/api/siri/*` request without a valid `Authorization: Bearer <API_TOKEN>` header returns HTTP `401` with `{"detail": "Invalid or missing bearer token"}` | Proof: `pytest tests/test_slice5_siri.py::test_siri_endpoints_require_bearer_token`
- [ ] `GET /api/siri/today` returns HTTP `200` with `date`, `blocks`, and `spoken_summary` | Proof: `pytest tests/test_slice5_siri.py::test_siri_today`
- [ ] `GET /api/siri/next` returns HTTP `200` with `block` (or `null`) and `spoken_summary` | Proof: `pytest tests/test_slice5_siri.py::test_siri_next`
- [ ] `POST /api/siri/tasks` creates a `pending` task and returns HTTP `201` with `task` and `spoken_summary`, or HTTP `400` on validation error | Proof: `pytest tests/test_slice5_siri.py::test_siri_create_task`
- [ ] `POST /api/siri/complete-current` marks the active `scheduled` block as `done` and returns HTTP `200` with `block` and `spoken_summary`, or HTTP `404` with `{"detail": "No active block", "spoken_summary": ...}` when none exists | Proof: `pytest tests/test_slice5_siri.py::test_siri_complete_current`
