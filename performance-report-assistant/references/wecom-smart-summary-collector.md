# WeCom Assistant and Smart Summary Collector

## Windows visual interaction (explicit and supervised)

The default collector still stops after visual-only entry. Use the separate
`--windows-visual` path only with fresh authorization for the selected stage.
The collector rechecks the exact window, foreground, occlusion, new-chat target,
editor geometry, empty conversation and the contents inside the editor. Never combine this mode
with explicit source selection, legacy mode or an entry/probe run.

For a known static-UIA client, start with the preview below. Use the actual
interview period in both commands. If using a custom UTF-8 prompt file, add
the same `--prompt-file` to both. Show the complete preview and explain that
the run generates new markers. Confirm supervision, the signed-in client,
window access, screenshots/OCR, clipboard replacement and a single submission.
The second command is the normal collection path. The shortcut override here
is specific to the tested client (Alt+Shift+D).

```powershell
python -B -X utf8 scripts/collect_wecom_smart_summary.py --windows-visual collect --period "YYYY-MM-DD..YYYY-MM-DD" --prompt-only
python -u -B -X utf8 scripts/collect_wecom_smart_summary.py --windows-visual collect --assistant-hotkey shift-alt-d --period "YYYY-MM-DD..YYYY-MM-DD"
```

- `new` clicks New Chat once and verifies the empty page. It does not type or access the clipboard.
  Dynamic suggestions and labels above the editor are ignored as source indicators.
  No suggestion is clicked, selected or removed. All stages check the editor interior
  for existing text or cards before starting a new conversation. Draft and collect
  repeat this check before focusing the empty editor. A missing placeholder,
  ambiguous border or unexpected content prevents input.
- `draft` starts a **new** conversation, verifies the blinking caret, pastes the
  marked prompt and checks the exact editor text. Selection and copy are limited to
  that verified editor. It leaves the draft unsent. Non-text clipboard data blocks
  the paste. The prior plain text is restored only if the clipboard is still owned.
  New `draft` and `collect` runs check clipboard formats before opening a window
  and again before pasting. If the first check fails, preserve the clipboard
  and ask the user to save anything they need, then copy plain text from Notepad
  before authorizing another run. Entry, `new` and resume skip this draft check.
  On Windows, Unicode text may include the registered CanIncludeInClipboardHistory
  DWORD. The visual draft path uses pywin32 to set zero for the temporary write
  and restore the original history marker with the prior text. Other registered
  formats, including HTML, still block the paste.
- `collect` starts another new conversation. It never submits an existing draft.
  It checks for an enabled arrow and attempts submission once. Only use
  `--assistant-enter-sends` if the local binding has been independently confirmed.
  The prompt requests a final standalone END-PRAS marker in addition to the normal
  first-line PRAS marker. The final marker must be visible immediately above a
  unique five-icon toolbar. The collector checks stability, clicks the overlapping
  squares, verifies clipboard change, both markers and a nonempty body, then
  removes the footer from output. The copied answer remains on the clipboard.
  A Windows answer may start with a separate `采集标识` heading, including the
  Markdown form `## 采集标识`. Only that single leading heading and blank
  separator lines may precede the exact standalone ID. The first nonblank line
  after the heading must match the current ID, including case. The last line
  must match the current END marker. The body must contain text and no other
  request marker. Both new and resumed collections apply the same checks.
  Standard output omits the optional heading and footer but retains the ID
  and body. The original Markdown stays on the clipboard.
- An uncertain result returns 75 and a marker. Preserve the conversation.
  With fresh authorization, use `--windows-visual collect --resume-fingerprint <PRAS-ID>`
  with the original period and original conversation in the foreground. Omit
  `--prompt-file`. If the user specifically authorizes bringing the one existing
  Assistant to the foreground, add `--resume-activate`. It fails on zero or
  multiple candidates and cannot open a new Assistant.
  This path never creates, pastes or resubmits a request. The result view must
  show the footer and toolbar, or the exact current header with text below.
  To scroll, the collector parks the pointer over that header without clicking
  and verifies the foreground, pointer and held keys before each wheel notch.
  Further movement requires overlapping pixels that prove the same content
  shifted upward. A toolbar, lost continuity or no movement ends a pass.
  The limit is three header-verified passes and 96 downward notches total
  per run. A fresh page check and exact footer are mandatory before copying.

The visual path loads OCR before its eight-second countdown. If the initial
foreground switch is denied, it waits up to 15 seconds for the selected window.
When the main window opens the Assistant, Windows can temporarily have no
foreground handle. Only during this transition, before seeing the Assistant,
the collector polls window metadata without reading controls, taking screenshots
or sending input. The shortcut and sidebar retain their four- and six-second
limits, capped by the run budget. A unique Assistant must stay in the foreground
with stable bounds for at least 250 ms. The main window and Assistant may be on
different displays. An unverified owner, external app, unexpected dialog or
lost candidate stops the run. Only an unchanged main window with no gap and
no visible Assistant allows sidebar fallback. The `entry_foreground` trace
records the route and timing without window identifiers.
Use `--entry-only --assistant-hotkey shift-alt-d` under supervision to check this
client without starting a chat or using the clipboard.
Loss of focus after acquisition stops the run. A single weak exact New Chat
label can be rechecked on a contrast-adjusted crop of that same frame. One
wider margin is allowed only if the first crop still reads exactly that
one name with a valid but low score. The confidence floor remains 0.75.
When placeholder boxes differ by at most three pixels but overlap poorly,
the writing area must be identical apart from a verified blinking caret.
The editor border must stay fixed. Dense text is allowed only in an already
verified editor after pasting. The full draft must match exactly.

After clicking Send or Copy, the pointer moves to the verified bottom edge
of the same window without clicking. During passive response polling a covered
frame is discarded. A visible overlap pauses checking for up to six seconds
with no capture or input. Once clear, stability and target verification start
again. The copy glyph may be grey or blue. Its shape, neighbouring controls,
unique footer and final clipboard checks are still required.

On 2026-12-16 the Codex installation on one Windows client passed a live
weekly collection in one process, from a new conversation and exact draft
verification through one submission, a long wait, one scroll pass, copy and
exact marker verification. This run used `--assistant-hotkey shift-alt-d`
and `--stable-seconds 5`. The reporting assistant used stdout for an in-chat
preview. The collector itself returns evidence, not the report. Recovery
of a different real response without another submission also passed.
These checks establish successful retrieval on that client. They cannot
establish complete chat coverage or individual ownership of team work.
Do not retry without new authorization.
Only supplied light-theme samples were used for offline replay. Changes in
layout, context chips, caret behavior, OCR, toolbar or arrow appearance can stop
verification. The collector cannot infer which messages WeCom will retrieve from
recommendation labels. Never save captured pixels or OCR text.
For offline validation use `_validate_visual_collection.py` and
`_validate_visual_samples.py <blank-image> <completed-image>` in scripts.

## Current route: Intelligent Assistant (大圆)

Windows entry verification and sidebar OCR use physical desktop coordinates. The requested rectangle must be covered by the current monitors, including when it crosses a seam. Pillow receives the absolute bounding box with `all_screens=True` and applies its own virtual-origin correction. Only the requested region goes to OCR. Gaps, monitor enumeration failure, unexpected dimensions and black frames stop verification. The trace distinguishes overlapping windows, unreadable bounds and the z-order scan limit without logging other window identities. Existing-window verification passed on the primary display on 2026-12-15. Shortcut entry also passed on a secondary display.

`collect_wecom_smart_summary.py` now defaults to the Intelligent Assistant on macOS and Windows. The collector identifies a WeCom-owned window and checks the Assistant heading, New Chat action, and composer. It reuses a verified open Assistant window, otherwise it attempts the configured hotkey and then a uniquely matched sidebar entry. The foreground window is checked before input and copying.

- Install the platform dependencies with `python -m pip install -r scripts/requirements-wecom.txt` using Python 3.11 or newer. macOS needs Accessibility permission for the process that runs Python. The screenshot/OCR sidebar fallback and visual verification of an unlabeled send button also need Screen Recording permission. Windows uses UI Automation and the separately installed Interception Python module and driver.
- When no Assistant window is already open, the collector tries the platform shortcut first: double Option on macOS or double Ctrl on Windows. It verifies the opened Assistant before continuing, or checks the sidebar if the shortcut does not open it. The trace records the chosen shortcut and whether it was attempted, verified, did not open the Assistant, or was disabled. For a different binding verified on the local Windows client, specify it with `--assistant-hotkey` (for example, `shift-alt-d`; the user's Windows client binds Alt+Shift+D, so runs on that machine use `--assistant-hotkey shift-alt-d`). Use `--assistant-hotkey off` to test the sidebar alone. The Windows default is covered by offline tests; its actual binding and response on the target client need live verification.
- Verify WeCom ownership and an exact title (`智能助理`, `智能助理大圆`, `大圆`, or Windows `企业微信-智能助理`) or heading. Reject ambiguous identities before capture. Prefer native controls. Only an empty or unrelated static UIA tree allows OCR fallback. Interactive controls or partial native targets block it.
- Check foreground, geometry and z-order before capture and after OCR. Overlap, unreadable bounds and traversal limits stop verification. Require a heading, unique New Chat target and a unique lower bordered editor with tool icons, send glyph and one placeholder row inside. Text alone cannot identify the editor. Require finite OCR confidence in [0,1] at least 0.75. Invalid scores cannot resolve ambiguity.
- Keep only redacted control counts, bounded role/geometry/enabled samples, anchor counts and decision reasons. Replay a blank-page image in memory with `_validate_attachment_visual.py`. A visual-only entry grants no interaction by default.
- When a shortcut and the current sidebar controls do not locate the Assistant, the collector tries to enlarge the main window once, reads its updated geometry, and checks the sidebar controls before OCR. Windows uses the native maximize action. macOS uses the current display's usable area in the existing desktop space. A recognized Assistant popup can receive its own enlargement attempt if the controls are incomplete. Each subsequent click is based on freshly verified control bounds.
- The Collector starts a new session and checks the prompt marker inside the composer before submitting. It only accepts copied content from the current response, with the exact run marker on the first line after any permitted Windows visual heading described above. `--assistant-enter-sends` is available for a locally verified Enter-to-send configuration when the text label on the Send control is unavailable.
- The date range is supplied in the prompt. Where specific sources are needed, repeat `--assistant-context "<visible source label>"` to require those labels above the composer. This verifies currently selected sources; the current implementation does not operate an unverified source picker. The exact set of messages retrieved by WeCom is not observable from the clipboard marker, so review the returned content before using it as report evidence.
- `--probe-only` requires an explicit absolute `--screenshot-dir` and inspects local window/control structure without activating a window or sending inputs; it records desensitized control diagnostics (totals, per-role counts, and a bounded deduplicated role/bounds/enabled sample) with its listing scope noted — names, text, and values are never written. `--entry-only` opens and validates the Assistant and exits before entering a prompt. Both retain the per-run diagnostics.
- Full collection prints the result to stdout by default. Explicit result paths must be absolute. Every live run requires fresh user authorization and active supervision; the state machine runs without interactive questions. Safe failure writes a bounded diagnostic run with the failed stage. macOS shortcut entry, narrow-window enlargement, sidebar entry, separate-window handoff, and uninterrupted full runs with synthetic and real monthly content passed live acceptance. Explicit conversation selection has partial live acceptance. Windows live coverage is listed above.
- Long requests use the same submitted prompt and marker. The local collector polls without calling a model, records the three-minute checkpoint in its run trace, and waits within the total runtime limit (30 minutes by default). It waits for a stable response with no execution signal, then scrolls only the verified answer's result area and checks the clipboard marker. Set `--global-budget-seconds` to the duration authorized for the run. `--max-wait-seconds` can impose an earlier generation deadline.
- Exit code `75` indicates a submitted request with a pending result. The trace records the PRAS marker. To retrieve it in a separately authorized run, keep the original conversation open and use `--resume-fingerprint <PRAS-ID>` with the original `--period`. This mode checks that conversation for the original prompt and continues waiting/copying without opening a new conversation or sending another prompt.

Before any live run, confirm the signed-in client, active supervision, target and scope,
capture/OCR permissions, clipboard access and any replacement, and any single Assistant
submission. Never send, delete, edit, or forward chat messages. Never retry automatically.
Use `--prompt-only` to review the prompt before collection. Keep failed diagnostics.

Native examples after authorization (add the verified local shortcut override when needed):

```text
python -u scripts/collect_wecom_smart_summary.py --entry-only
python -u scripts/collect_wecom_smart_summary.py --period "YYYY-MM-DD..YYYY-MM-DD"
```

## Legacy route: Windows Smart Summary

The remaining sections document the retained legacy implementation. Use `--legacy-smart-summary` with a Windows client that still has the original Smart Summary screen. The legacy flags and historical validation details below refer to that route.

This collector is a user-supervised desktop automation path. Do not describe it as unattended, generally stable across environments, cross-platform, or compatible with all WeCom UI variants.

## Legacy operational baseline

The legacy route previously passed supervised end-to-end validation, but every future live run still requires fresh user
authorization and active supervision. Preserve these implemented safeguards:

- temporarily request system/display awake during supervised automation and release it on exit;
- print stage progress to the terminal with unbuffered Python (`python -u`); never display an overlay that could enter
  screenshots or affect OCR;
- treat old Smart Summary results and old fingerprints as history only, then use the trusted `+` path to create a new
  current-period summary;
- after current result-page context is confirmed, search the lower combined bottom-of-window action area even when
  `main_body` OCR misses action signals;
- retain `lower_combined_search`, `combined_text_preview`, and `action_signals_found` diagnostics;
- require the exact current fingerprint in the final clipboard text.

## Supported Modes

Primary path:

- `desktop_automation`: supervised full-auto collection. User authorizes and supervises; script performs window
  recovery, Smart Summary entry, new summary creation, prompt paste, start click, result wait, copy, and fingerprint
  verification. The verified result prints to stdout by default; Markdown/JSON files are optional explicit exports.

Diagnostic / fallback:

- `--entry-only`: supervised acceptance of navigation only. Finds and maximizes WeCom, invokes the same entry localization/click/content-page verification as full-auto, then exits. Never pastes a prompt, starts generation, copies results, or deletes diagnostics. Diagnostics are retained in a fresh temporary run directory, or a fresh child of explicit `--screenshot-dir`. Start from an ordinary WeCom page to validate actual entry navigation. Example: `python -u scripts/collect_wecom_smart_summary.py --legacy-smart-summary --entry-only`.

- `--probe-only`: read-only diagnostic. It may find, foreground, and normalize the WeCom window, then capture screenshots, OCR regions, classify page state, and write trace output. It must not click business controls, paste, or copy. Requires explicit `--screenshot-dir`.
- `--prompt-only`: generate prompt and exit. File-free.
- `--semi-manual`: user handles WeCom manually.
- `--manual-input`: user provides summary text; script only wraps Markdown/JSON.

Manual, prompt-only, and semi-manual modes are fallback/debug paths, not the recommended main path when the user asks for supervised full-auto collection.

## Preview-First Collection (Preferred Evidence Flow)

The preferred flow for collecting WeCom Smart Summary as evidence within a report session does not create persistent Markdown/JSON files:

```bash
python -u scripts/collect_wecom_smart_summary.py --legacy-smart-summary --period "YYYY-MM-DD..YYYY-MM-DD"
```

This invocation:

1. Auto-creates a run-specific diagnostic directory under the OS temporary directory (`%TEMP%\wecom_runs\<run-id>\`).
2. Runs the full supervised automation (all safety gates active).
3. Prints the verified result to stdout (no Markdown/JSON file created).
4. On success, cleans the temporary diagnostics directory under the existing guarded cleanup logic.
5. On failure, retains exactly one run-specific diagnostic bundle with `failure_summary.md` under the temp directory and reports its path.

To save persistent Markdown/JSON result files, pass explicit `--output` and `--output-json` with absolute paths:

```bash
python -u scripts/collect_wecom_smart_summary.py --legacy-smart-summary --period "YYYY-MM-DD..YYYY-MM-DD" \
  --output E:\confirmed-output\wecom.md \
  --output-json E:\confirmed-output\wecom.json \
  --screenshot-dir E:\confirmed-output\wecom_runs\<run-id>
```

To retain diagnostics on success, pass `--diagnostics-policy keep` with an explicit `--screenshot-dir`:

```bash
python -u scripts/collect_wecom_smart_summary.py --legacy-smart-summary --period "YYYY-MM-DD..YYYY-MM-DD" \
  --screenshot-dir E:\confirmed-output\wecom_runs\<run-id> \
  --diagnostics-policy keep
```

Agents must use `python -u` so stage output is visible to the supervising user.

## State Machine

Implemented page states:

- `main_page`: ordinary WeCom chat/workbench/contact page.
- `summary_unknown_page`: Smart Summary context exists but page type is unclear.
- `summary_history_page`: old Smart Summary result is visible.
- `summary_input_page`: new summary input page.
- `summary_generating_page`: generation in progress.
- `summary_result_page`: current generated result page.
- `terminal_failure`: unsafe or unrecoverable state.

Expected flow:

```text
ensure_wecom_foreground
-> capture_and_classify_page
-> main_page: open Smart Summary entry
-> summary_history_page: click trusted + to create current summary
-> summary_input_page: paste prompt and verify fingerprint on screen
-> click start
-> wait until current result evidence appears
-> copy result from verified result page
-> verify clipboard contains exact current fingerprint
-> save Markdown/JSON (only when --output/--output-json provided)
```

History result pages are not current evidence. If Smart Summary opens to an old result, the collector must create a new summary with the trusted `+` path before pasting the current prompt.

## Region Model

Navigation entry localization is independent of the summary history list: search visible controls named exactly `智能总结` within the target window and left navigation envelope, then fall back to OCR of the visible `app_sidebar` crop. Whitespace in OCR labels is ignored; partial names and multiple distinct targets are rejected. No fixed-coordinate entry probe or menu scrolling is allowed. Recheck the target and window before clicking, then require a recognized Smart Summary content page within three bounded checks. Failure stops the run and retains diagnostics. The navigation envelope remains the left 17% of the window; hidden, renamed, or radically redesigned navigation requires manual entry.

The collector uses normalized window-relative regions instead of full-window OCR as the main loop:

- `app_sidebar`: Smart Summary entry evidence.
- `summary_sidebar_header`: trusted `+` new-summary button.
- `summary_history_list`: history list evidence.
- `main_header`: content title/header evidence.
- `main_body`: input area, generated result body, and result actions.
- `bottom_action_bar`: supplemental action area.
- `right_scrollbar`: scroll state evidence.

## Fingerprint Rules

Each automatic run generates a unique OCR-friendly fingerprint:

```text
PRAS-YYYYMMDD-HHMMSS-1234
```

Prompt must instruct WeCom to preserve the fingerprint as the first line of the summary. The collector must:

- verify the fingerprint is visible on screen after paste before clicking start;
- use exact/fuzzy/prefix fingerprint evidence plus result context while waiting;
- require the final clipboard text to contain the exact fingerprint before saving.

Do not relax final clipboard verification.

## Copy Rules

Allowed copy strategies after current result context is confirmed:

- real template match if a valid copy template exists;
- constrained OCR inside `main_body` / result action area;
- lower combined bottom-of-window OCR and action-row geometry for fixed bottom action bars;
- bounded result-area scrolling;
- action-row geometry fallback for merged or partially missed result actions.

Forbidden copy strategies:

- right-click copy;
- unknown-area `Ctrl+A/Ctrl+C`;
- fixed-coordinate multi-point probing;
- whole-window arbitrary OCR click;
- continuing after foreground leaves WeCom.

Current real `copy_1080p_light.png` template is not required for the accepted path. If future repeated runs show copy instability, first inspect the failed run-specific diagnostics before creating a narrow task for a real copy template or additional result-action-row hardening.

## Safety Boundaries

Allowed:

- find, foreground, and normalize WeCom window;
- take screenshots and write diagnostics;
- regional OCR;
- OpenCV template matching;
- verified target clicks;
- prompt paste;
- start-summary click;
- bounded result-region scroll;
- verified copy-button click;
- clipboard read and fingerprint verification.

Forbidden:

- read local WeCom databases;
- call or spoof WeCom APIs;
- send, delete, edit, or forward messages;
- handle login, verification codes, or security dialogs;
- continue when WeCom is not foreground;
- click/paste/copy on unknown page state;
- interact with member-selection dialogs;
- left-menu vertical scanning;
- multi-fixed-coordinate probing;
- unknown-area `Ctrl+A/Ctrl+C`;
- right-click copy.

## Diagnostics Lifecycle

### Full-Auto Without Explicit --screenshot-dir (Preview/Evidence Flow)

When `--screenshot-dir` is not provided, the script auto-creates a run-specific directory under the OS temporary directory (`%TEMP%\wecom_runs\<run-id>\`).

- **Success**: diagnostics are cleaned automatically under the guarded `_cleanup_run_diagnostics` logic. The empty parent `wecom_runs` directory is also removed if it contains no other runs.
- **Failure**: exactly one run-specific diagnostic directory is retained under `%TEMP%\wecom_runs\<run-id>\` with `trace.jsonl`, screenshots, OCR, region crops, and `failure_summary.md`. The path is printed to stdout.
- No Markdown/JSON result files are created unless `--output`/`--output-json` are explicitly passed.

### Full-Auto With Explicit --screenshot-dir

When an explicit absolute `--screenshot-dir` is provided:

- **`--diagnostics-policy on-failure` (default)**: cleans the run-specific diagnostic directory after successful output save and fingerprint verification. Cleanup is guarded by run-directory identity checks and final-output-file checks; it must not delete final outputs or user files.
- **`--diagnostics-policy keep`**: always retains diagnostics.
- Failed runs always keep diagnostics and write `failure_summary.md` in the run directory.

### Probe-Only

`--probe-only` is diagnostic by nature. It requires an explicit absolute `--screenshot-dir`. Diagnostics may be retained for inspection.

### Cleanup Safety Gates

`_cleanup_run_diagnostics` enforces:

1. Rejects system/root/home/Desktop/Downloads/drive-root paths.
2. Requires directory name matching `YYYYMMDD-HHMMSS-XXXX` run-id pattern, or parent named `wecom_runs` with `trace.jsonl` present.
3. Rejects directories containing final output files (`.md`, `.json`, `.docx`, `.xlsx`, `.pptx`) except allowed diagnostics (`trace.jsonl`, `failure_summary.md`).

Failure diagnostics must not be silently deleted before analysis. Cleanup after failure is a separate, explicitly authorized action.

### Failure Reporting

On failure, report:

- current stage;
- page state and confidence;
- present and missing signals;
- run directory path;
- whether retry is safe;
- whether manual input is recommended.

## Live Test Rule

Do not run full-auto WeCom live automation unless the user is supervising and explicitly authorizes it in the current conversation.
