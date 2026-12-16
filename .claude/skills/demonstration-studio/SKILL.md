---
name: demonstration-studio
description: How to work on the ICUMS Simulator demonstration studio (recording an instructor in the simulator, converting the recording into Theory & Practical guide steps and assessment checks, and the learner guide). Use for any bug, feature or question about demonstration recording, conversion, guided practicals, step screens, or recording-only save services.
---

# Working on the demonstration studio

This skill has two parts: **how to work** (the habits that made this feature
finally work) and **how the system fits together** (so you don't have to
rediscover it).

---

## Part 1 — How to work

### 1. Classify the message first (AGENTS.md)
Each of Bernard's messages is a question, statement, comment, command,
request, or design discussion. Answer questions without editing.
"Fix X" means X only. "Don't fix anything" means read and report only. When
the scope is unclear, ask before editing. Theme, styling and user-facing copy
are **locked**: propose them and wait for a yes. Step text generated from a
recording is content, not locked copy. New UI status strings are copy.

### 2. Diagnose from the real recording, not from theory
When Bernard says "it didn't work", look at what was actually captured
before touching code:

```bash
# Django shell scripts (Postgres dev DB). Write the script to $TEMP, then:
PYTHONIOENCODING=utf-8 DJANGO_SETTINGS_MODULE=config.settings.local_postgres \
  .venv/Scripts/python.exe manage.py shell -c "exec(open(r'$(cygpath -m "$TEMP/x.py")').read())"
```

- List the session's events in order: `session.events.order_by("sequence")`.
  Print sequence, event_type, action_code, route_name, label and
  control_kind. Order newest sessions by `created_at`; the session field is
  `state`, not `status`.
- Re-run `hybrid.conversion.proposals_for(session)` on that session and read
  the steps it produces.
- Check the server logs (`preview_logs`) for 4xx/5xx errors on the save
  endpoints.

Most bugs show up in this event list. Two examples: a 500 from the wrong
parser, and steps filed under the wrong screen because the screen wasn't
registered.

### 3. Find root causes, not symptoms
Ask why the data looks wrong, then fix it at the source. Example: steps
landed on "Create a UCR declaration" because the Preparation Application
screen was missing from the step-screen list. The fix was to register the
screen, not to patch step labels.

### 4. Reuse the ordinary code path
Recording-only save services (`scenarios/demonstration_*.py`) must call the
**same parser and validators** as the normal views
(`views._parse_application_payload`, `views._validate_ucr_attachments`,
`views._save_ucr_attachments`). Pass in a scoped lookup instead of
re-implementing the logic. Hand-written copies drift and crash.

### 5. Keep record screens out of the old guide registry
`SIMULATOR_BINDING_ROUTES` is also used by the older scenario guides, which
call `reverse(route)` with **no arguments**. Never add a route that needs an
id to it. Record screens go in `STEP_RECORD_SCREENS` instead; lesson steps use
`STEP_SCREENS` (both live in `scenarios/bindings.py`).

### 6. Test the way the bug happened
- Write a test that replays the real event shape, using the helpers in
  `tests/test_demonstration_conversion.py` (`recording`, `drive`, `act`,
  `typed`, `chose`, `clicked`, `stop`). Include out-of-order arrivals when
  they matter.
- Use `override_settings(...)` as a **context manager** for MEDIA_ROOT.
  Mixing pytest-django's `settings` fixture with
  `@override_settings(DEMONSTRATION_RECORDING_ENABLED=True)` leaks the flag
  into other tests.
- New recorder `control_kind` values must also be added to
  `DEMONSTRATION_INTERACTION_KINDS` in `hybrid/demonstrations.py`. If you
  forget, the server rejects them.
- Run the full suite in the background:
  `.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider`. These are
  known flaky and pre-existing:
  `test_stage3_opening_lifecycle::test_concurrent_first_opening_returns_the_one_persisted_generation`,
  the UCR save race, isolation concurrent allocation, and the stage2e studio
  live branch. Before calling a failure pre-existing, prove it on HEAD in a
  temporary `git worktree`.
- When a change deliberately alters behaviour, update the old test and say
  why in your report.

### 7. Verify, then report plainly
- After template or Python edits, restart the dev server: `preview_stop`, then
  `preview_start` with `django-dev`. Bump the `?v=` on any JS or CSS you
  change.
- Report in this order: what was wrong, what you changed, what the tests say,
  and what is still open.
- Put any decision that is Bernard's to make as one question at the end.
- Report a new problem you found; don't fix it unasked.

### 8. House rules
- Commit only when asked. Never push. Never use `git stash`. Never commit
  `.claude/` unless asked.
- Use fictional data only.
- Never echo the test credentials in `tmp/studio/`.
- Bernard's quota is limited. Read only the line ranges you need with
  `sed -n`/`grep -n`, make mechanical edits with small Python heredoc scripts
  (each one asserts that the old text exists), and don't re-read files after
  editing them.
- Watch heredocs: inside a non-raw Python string, `"\\b"` becomes a literal
  backspace. Check regexes with `od -c`.

---

## Part 2 — How the system fits together

```
Instructor in simulator ──► demonstration-recorder.js ──► POST interaction batches
        │                                                        │
        │ page loads / saves (server-side, instant)              ▼
        └──────────────► DemonstrationEvent (sequence, event_type, action_code,
                          route_name, payload{label, section, value|selection,
                          control_id, control_kind, source})
                                   │
              hybrid/conversion.py proposals_for(session)
                                   │  steps (open/click/type/choose/tick/pick/attach)
                                   ▼
            apply_proposals → PracticalStep + VerificationCondition
                                   │
     learner: hybrid/views.py guide_steps → templates/hybrid/workspace.html
              → static/js/guided-practical.js (highlights, auto-completes)
     marking: hybrid/assessments.py mark_checks (captured_values → checks)
```

### Recorder (`static/js/demonstration-recorder.js`)
- `kindOf` maps controls to kinds: input, select, checkbox, radio, search,
  textarea, button, link, row, form, file.
- Values the page fills in itself carry `source` (`script` or `lookup`).
  Conversion turns these into notes, not steps.
- Interactions are flushed in batches (FLUSH_SIZE 20, FLUSH_DELAY 2000 ms).
  Page opens and record saves are written by the server immediately.
  **Clicks therefore often arrive after the save or page they caused.** This
  is the main open problem (see the audit).
- The allowlist of routes and methods is `DEMONSTRATION_ROUTE_PERMISSIONS`.

### Recording-only saves (`scenarios/demonstration_ucr.py`, `demonstration_consignment.py`, `demonstration_mda_boe.py`)
- Records carry `demonstration_session`. Read them through `all_objects`;
  `objects` hides them.
- Every save writes a record event (for example `ucr.saved`,
  `consignment.saved`, `mda.saved`, `mda.submitted`).
- Discarding a recording deletes its records and attachment files (via
  `transaction.on_commit`).

### Conversion (`hybrid/conversion.py`)
- Navigation to a screen in `STEP_SCREENS` creates an "open" step, or upgrades
  the previous plain click into "click that opens the screen". A record
  screen the app moves to right after a save is folded into the save's step.
- `_pair_saves_with_clicks` links each record event to the nearest button
  click.
- Typing the same field again keeps the last value. Popup searches fold into
  the pick. Self-filled values become one note per section, and repeated or
  cleared refills are dropped.
- File inputs, or the legacy label "Attached file", become one `attach` step
  per file; the demonstration's file name is not shown.
- `captured_values` feeds the assessment check picker. UCR document rows with
  a file give `document:<code>` checks.

### Learner guide (`static/js/guided-practical.js`)
- Each step carries `screen_url` (a screen the learner opens directly) or
  `screen_path` (a regex for a record screen such as `/single-window/ucr/\d+/`).
  `atScreen` and `onScreen` use these.
- A field step completes when the frame's field matches its value; an attach
  step completes when the field has a file. Clicks that save are checked on
  the server ("Check my work").

### Known gaps
- Native `window.alert` save messages don't appear in the built-in browser
  pane; they are not errors, and Chrome shows them.
- See `docs/audit-2026-12-04-demonstration-recording.md` for open findings:
  event ordering, a radio label on the Preparation screen, the MDA showing
  "Approved" before Submit, tab-click noise, and the BOE leg not yet recorded.
