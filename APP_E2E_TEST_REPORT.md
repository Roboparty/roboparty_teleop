# `app` data collection platform: end-to-end test report

- Repository: `/opt/repo/work/roboparty_teleop`, branch `app/main`
- Tested at commit `ac08570`. During testing, HEAD moved to `c2d5996` (two commits by someone else: a QC CSS fix and removal of the LAN default-password guard). Every finding below was rechecked against `c2d5996`.
- Reference recorder: `rp1_deploy_wbc` `origin/dexhand` (`cd97f9f`), `src/capture_recorder/*`, `docs/capture_cn.md`
- No repository code was edited. All drivers, fixtures, and scratch tests are under `/tmp/rp_e2e`. Production data (`app/backend/data/production`) was not touched.

## 1. Summary

The main capture flow, readiness gates, review/redo, the end-of-batch wizard, transfer validation, cleanup confirmation, auth basics, and the board-recorder contract all behaved correctly under simulation. Existing test suites all pass.

There are **three high-severity problems** that should block a release:

1. **Recording deadlock.** If the board recorder restarts while recording, or the app crashes while recording and the board session is gone, the capture station is stuck with "result unknown" permanently. It survives app restarts. The only way out is editing the SQLite `settings.active_segment` row.
2. **LAN exposure with default or empty credentials.** Commit `c2d5996` removed the guard that refused `--allow-lan` with the default `admin/admin` password. There is no login rate limit, and setting `RP_APP_ADMIN_PASSWORD=""` makes an empty password valid. A production instance is currently running as `rp-app --port 8090 --host 0.0.0.0 --allow-lan` on this machine. I did not test its credentials.
3. **QC can be marked "passed" while L1 checks fail.** When there is no replay report, nothing stops "passed" even with a missing required topic. This was verified on a recording missing `/imu`, which was then archived.

## 2. Test matrix and results

| Area | Method | Result |
|---|---|---|
| Backend unit/integration suite | `pytest` (app/backend venv) | PASS, 457 passed |
| Frontend type check | `tsc --noEmit` | PASS |
| Frontend unit tests | `vitest` | PASS, 408 passed (34 files) |
| Root recorder/ROS tests | `/usr/bin/python3` + ROS Humble | PASS: capture_interfaces 29, capture_environment 11, recording 11, ros_to_lerobot 4 (+1 skipped) |
| Capture interfaces build | colcon build to `/tmp/rp_e2e/install_ci` | PASS, `check_capture_interfaces` OK |
| Auth and access control | HTTP/WS driver against mock server | PASS with findings (§3) |
| Full capture flow (3 segments: accept, redo, accept; wizard; task completion) | HTTP driver, mock mode | PASS |
| Capture edge cases (invalid commands/args, wizard locks, idempotent exit) | HTTP driver | PASS with findings |
| Trial batch over-target (E2) | fresh trial batch | PASS: 2nd segment refused `TRIAL_DONE`, `target` arg ignored, plan = 1 |
| Completed task re-select | `task_select` | PASS: `409 TASK_COMPLETED` |
| Concurrent `record_start` x5 from following (E4) | thread pool | PASS: exactly 1 confirmed, 4 `BUSY` |
| `record_start` x4 while recording (E3) | thread pool | PASS: all `BUSY` |
| Concurrent `stop_save` x3, `accept` x3 | thread pool | PASS: exactly one succeeds each time |
| Duplicate `command_id` (same command) | replay | PASS: identical receipt replayed |
| Duplicate `command_id` (different command / later retry) | replay | FINDING L1 |
| Marks: duplicate tag | 5 marks with same tag | By design: one mark per tag per segment (`capture.py:656-681`) |
| Data module classification (12 injected sessions) | fixtures in mock raw dir | PASS with findings M1 |
| Transfer validation and job | API | PASS with findings M6 |
| QC L1–L4, save validation | API | FINDING H3 |
| Replay open/build/heartbeat/close, rrd fetch | API | PASS |
| Cleanup plans (local/robot), acks, confirm text, one-shot plans | API | PASS |
| CSV export | API | FINDING M3 |
| Probe worker vs simulated ROS recorder | `probe_harness.py` + `fake_recorder.py` (ROS_DOMAIN_ID=77) | PASS: latched idle, start idempotency, takeover with right/wrong id, final counts |
| App crash (SIGKILL) mid-recording, restart x2 | mock server | FINDING H1 |
| Board recorder restart mid-recording, app alive | scratch pytest using the real engine | FINDING H1 |
| Double launch on same data dir | accidental, then code-confirmed | FINDING M4 |

## 3. Findings

Severity: **High** = blocks release (data loss, station lockup, security). **Medium** = wrong data or state the operator may act on. **Low** = consistency, hardening, or UX.

### High

**H1. Capture station deadlocks after the recorder session is lost mid-recording**
- Trigger A (reproduced on the mock server): the app is SIGKILLed while recording, and the board no longer reports that session (recorder restarted or session gone). After restart, `result_unknown=True`. `refresh_status` returns `idle` but changes nothing. `follow` and `record_start` return `RESULT_UNKNOWN`, `stop_save` and `wrap_up` return `NOT_RECORDING`, `orphan_stop` returns `NO_ORPHAN`, and `restore` returns `ALREADY_STANDBY`. `trial_cancel` returns `BATCH_LOCKED`. Wizard step 1 fails ("请先核对板端录制状态和保存结果"), so the batch cannot be ended. The state persisted across a second clean restart.
- Trigger B (reproduced with the real engine in a scratch test, `/tmp/rp_e2e/scratch/test_recorder_restart.py`): the app stays up, the board recorder dies mid-recording and comes back `idle` with empty ids. Same outcome: after `refresh_status`, `stop_save`, and `wrap_up`, `result_unknown` stays True and `active_segment` stays persisted.
- Cause: `workflow/capture.py:223` sets `result_unknown=True` for an idle status that doesn't match the segment. `cmd_refresh_status` (`workflow/capture.py:631-650`) only clears when `not rec.was_recording` **and** `not rec.seg.session_id` (line 641). A segment that ever reached "recording" always has a `session_id`, so the only exit is the board later reporting that same session as saved/incomplete, which a restarted recorder never does. `workflow/engine.py:92` re-arms `result_unknown` on every startup from `settings.active_segment`.
- Docs disagree with the code: `backend/docs/capture.md:469` says `refresh_status` clears the active segment when the board reports a fresh idle. `capture.md:684` promises guidance to "refresh or take over". The UI design (`frontend/docs/capture/design.md:354`) promises a "直接复原 (放弃本段)" exit, but `restore` refuses when the robot is already standing.
- The existing test `tests/workflow/test_recording.py` (`test_start_timeout_and_recording_ownership`, last lines) asserts that a foreign idle keeps `result_unknown`. That covers ownership safety but not recovery.
- Impact: realistic on a board power cycle, a `capture_session` crash, or an app crash. The whole station is unusable until someone edits the DB.

**H2. LAN mode with default or empty admin password, no brute-force protection**
- Commit `c2d5996` deleted the check in `gateway/app.py` that refused `allow_lan` with the default or blank password. The test was rewritten to accept `"admin"`, `""`, and `"   "`.
- `config.py:198`: `os.environ.get("RP_APP_ADMIN_PASSWORD", "admin")`. An empty env var yields password `""`. Verified: with `admin_password=""`, login with an empty password returns 200.
- No rate limit or lockout: 25 wrong attempts, then a correct one, all accepted.
- The session cookie is `HttpOnly; SameSite=strict` (good), but it isn't marked `Secure`, which is expected on plain-HTTP LAN.
- Observed on this machine: `rp-app --port 8090 --host 0.0.0.0 --allow-lan` (production mode, not started by me). Anyone on the LAN who can reach it and guess `admin/admin` can operate the robot workflow and delete recordings.

**H3. QC "passed" accepted while L1 checks fail (no replay report case)**
- `library/validate.py:21-37` and `frontend/web/src/features/data/QcPage.tsx:31` block "passed" only on unacknowledged replay **warnings**. Failed L1 checks (for example a missing required topic) are not considered.
- `qc/service.py:147`: when the replay cache is invalid or absent, `suggested=None`, so the UI gives no hint either.
- Verified: session `…_miss02` (status `saved`, `/imu` missing, no replay report) was saved as QC `passed` and then archived.
- Docs (`backend/docs/data.md` §6.1) list only warning acks and reason as strong validation, so the gap is in the spec too.

### Medium

**M1. Damaged sessions classified as normal "pending transfer"**
- `library/rules.py:254-271` (`is_abnormal`/`stage_of`) do not consider these cases:
  - `nobag07`: no `bag/` directory → shown as normal `pending_transfer`. Only the transfer job later fails with "Missing session.json, bag/metadata.yaml or bag/*.mcap".
  - `miss02`: `status: saved` but `missing_topics: ["/imu"]` → normal.
  - `idmm09`: `session_id` ≠ directory name → normal. This can collide or mislink in the DB.
- Impact: operators transfer and QC broken data. Problems surface late, or (with H3) never.

**M2. Archived recording reverts to "pending transfer" after its local copy is deleted**
- `library/rules.py:235-236` and `270-271`: `eff == "saved" and local_state != "present"` is checked **before** `archived`, so an archived, QC-passed record whose local copy was cleaned up returns to the transfer to-do list. `archived` and the QC result are preserved, but the stage is wrong. Re-transferring could produce duplicate archive work.

**M3. CSV formula injection in sheet export (CWE-1236)**
- `library/export.py:50-58` writes cell values verbatim. Notes and wearer names such as `=HYPERLINK(...)` or `+cmd|...` are exported as live formulas. The UTF-8 BOM makes Excel open the file directly. Fix: prefix `= + - @ \t \r` with `'`.

**M4. No single-instance lock; a second launch destroys the live admin token**
- Observed: a second `rp-app` on the same `--data-dir` ran full startup (DB open, engine init, mock seeding) and only then failed with `[Errno 98] address already in use`. Startup wrote its own `admin.token` (`gateway/runtime.py:153`, `192-202`), and shutdown deleted it because the content matched its own token (`runtime.py:181`, `204-210`). The surviving server then had no token file, so `rp-app auth` and the admin kick (the only recovery for M5) stop working until it restarts.
- Two engines briefly opened the same SQLite DB and ran restart recovery against it.

**M5. Abandoned client holds the account seat for 300 s**
- A browser that closes without logging out keeps the seat for the grace period (`auth/seats.py`, `auth_seat_grace_s`). New logins land in "watch" mode, and `occupy` returns `409 ACCOUNT_IN_USE` even though the holder is offline. Recovery requires `rp-app auth` kick on the host, which M4 can break.

**M6. Partially successful transfer job reported as failed**
- `jobs/engine.py:394-396`: one failed item marks the whole job `failed`. Observed: 7 of 8 items transferred and verified, but the job shows failed. Operators may redo completed work or distrust good copies.

### Low

- **L1. Command receipt cache ignores the command name and caches errors** (`gateway/commands.py:29-57`). Reusing a `command_id` for a different command replays the old receipt with 200, so `batch_start` silently didn't run (it returned the earlier `note` receipt). A `record_start` that failed with `BATCH_NOT_OPEN` keeps returning that error when retried with the same id after the batch opens. The shipped UI generates a fresh id per call (`frontend/web/src/shared/api/http.ts:186`), so the UI is not affected. Also, the comment at `commands.py:49` assumes confirm resubmits reuse the id, which the UI doesn't do.
- **L2. Inconsistent error format.** Malformed JSON or a wrong `args` type returns FastAPI's `422 {"detail":[…]}` instead of the app's `ErrorDetail` shape. Frontend error rendering may show nothing useful.
- **L3. Input limits.** A 20,000-character `note` is accepted. Batch names are silently truncated to 40 characters (`workflow/batch.py:105`). Values like `../../etc/evil` and `<script>…` are accepted as batch name and wearer. They are display-only, and React escapes text, but this was not verified in a browser. The wearer value is persisted in `settings.wearers` and exported to CSV (see M3).
- **L4. Supplementing acceptance on an already-sheeted record** silently creates revision 2, without a confirm.
- **L5. Data routes without the operator lease:** replay heartbeat and close (`gateway/data_routes.py:122-124`), notice dismiss (`:167`), cleanup scopes (`:173`). A watcher session can dismiss notices that the operator hasn't seen.
- **L6. Data-page redo after a rejected QC** appends a redo request to an already closed batch (`batch_closed: true` reported). A second redo returns `already=true`. It's unclear who picks it up.
- **L7. Mock fixtures don't match the real recorder.** `library/mock_data.py:37-38` (and the mock session.json): `error: null` (real: `""`), EGO 1280×720 (real 1920×1200), IMU 200 Hz (real 400 Hz), firmware 1.4.2 / SDK 0.9.8 (real SDK 2.9.0). Also, the mock recorder writes the session directory only at stop, while the real one creates it at start with `status: recording`. Mock-mode tests can't catch schema, size, or rate regressions, or crash-left `recording` directories.
- **L8. Naming overload:** a segment's `trial` flag means "first-segment trial check" (`workflow/capture.py:151`), unrelated to a trial batch.
- **L9. The probe accepts a `starting` state** (`robotlink/probe.py:24`, `probe_worker.py:69`) that the recorder never emits. Harmless.

### By design (verified, no action)
- The first eligible writer auto-becomes operator (`hub/state_hub.py:229`). A second tab in the same session takes over, and the old tab gets `403 NOT_OPERATOR`.
- `change_wearer` invalidates calibration.
- Marks are unique per tag per segment.
- Cleanup: a local delete with an info-level risk runs without an ack. A robot delete requires acks (`NOT_ARCHIVED`, `NOT_INSPECTED`, `NO_LOCAL_COPY`). Plans are one-shot, and the confirm text must be exactly `删除`.

## 4. Not tested (needs hardware or a browser)

- Real robot board: SSH board services (`screen` sessions), joint reset/robot controls, real `/recording/*` services on the board.
- Real teleop process and input devices (PICO, PN-Link, DJ06), calibration, input-timeout faults.
- Real-mode server with the probe end to end. The probe worker was tested standalone against the simulated recorder, and the app engine through scratch tests. The two were not combined in one real-mode server.
- Recorder faults not run: `FAKE_FAIL_AFTER` auto-incomplete, takeover when `/recording/stop` is unavailable, stale status (>3 s) during recording, disk-low gate.
- Content of real MCAP bags, replay (`.rrd`) built from real data, the smoothing job, conversion to LeRobot on real recordings.
- Frontend UI in a browser (layout, keyboard shortcuts, confirm dialogs, rendering of hostile strings). Only unit tests and the type check ran.
- Real task platform sync (only the local admin experience task was used). Performance at realistic library sizes.

## 5. Recommended fixes, in priority order

1. H1: give `refresh_status` (or a confirmed "abandon segment" command) a way to clear an active segment when the board reports a fresh idle and the session is no longer live. Persist the segment as `incomplete`/`unknown` for the data page, and let wizard step 1 pass after that. Add a restart test for this exact path.
2. H2: restore the LAN password guard, treat an empty `RP_APP_ADMIN_PASSWORD` as unset or refuse it, and add login throttling.
3. H3: block "passed" when any L1 check fails or when the replay report is missing. Apply this in `validate_qc` and `QcPage`, and update `data.md` §6.1.
4. M1/M2: flag missing `bag/`, non-empty `missing_topics`, and an id/directory mismatch as abnormal, and order `archived` before `pending_transfer`.
5. M3, M4, M5, M6, then the Low items.

## 6. How to reproduce

All under `/tmp/rp_e2e`. Mock server: `cd app/backend && .venv/bin/rp-app --mock --port 18090 --data-dir /tmp/rp_e2e/data`.
- `e2e_auth.py`: auth and access. `e2e_flow.py`: full capture flow (`flow.out`). `e2e_edges.py`, `e2e_edges2.py`: edge cases and concurrency (`edges.out`, `edges2.out`).
- `e2e_data1-5.py` plus `injected.json`: data module, using 12 injected sessions with prefix `20261218_213610_`.
- `crash_a.py` … `crash_e.py`: crash mid-recording and recovery attempts (kill the server with `kill -9` between `a` and `b`).
- `scratch/test_recorder_restart.py`: board-recorder restart deadlock. Run with `cd app/backend && PYTHONPATH=tests .venv/bin/python -m pytest /tmp/rp_e2e/scratch/test_recorder_restart.py -s -p no:cacheprovider --rootdir=/tmp/rp_e2e/scratch -o asyncio_mode=auto`.
- `scratch/empty_pw.py`: empty-password login.
- `fake_recorder.py` and `probe_harness.py`: simulated ROS recorder and probe worker (`ROS_DOMAIN_ID=77`, `ROS_LOCALHOST_ONLY=1`, interfaces in `install_ci`).
