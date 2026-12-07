# JARVIS Premium UI — Feature & Bug-Hunt Guide

Use the unique marker `JARVIS_QA_20260714` in every reminder, memory, file,
event, email, routine, or research job created during testing. That makes every
test artifact easy to find and remove.

## Before each test pass

1. Quit JARVIS from the tray, then start the current source again:

   ```powershell
   cd C:\Users\janiy\OneDrive\Desktop\jarvis
   & .\venv\Scripts\python.exe .\main.py
   ```

2. Keep the PowerShell console visible so exceptions and routing messages are
   captured.
3. Run the critical routing calls once by voice and once in the dashboard input.
   They should behave the same unless the test explicitly says otherwise.
4. For confirmation tests, say **No** first and verify that nothing changed.
   Then repeat with a disposable target and say **Yes**.
5. Do not approve an actual shutdown, restart, broad delete, or real-account
   message unless you intentionally want that side effect.

## 1. Critical routing regression

Run this entire block by voice, then repeat it through the typed dashboard input.

```text
Show the dashboard
Minimize the dashboard
Open the memory widget jar
Open the plug
Open the settings
Open the diagnostics panel please Jarvis
Open the
Open it
What's the dashboard?
Show the dashboard and open the clock widget
Open the camera then close the camera
Open Notepad and what time is it
Stop
Go back to sleep
Quit JARVIS
```

Expected:

- Dashboard commands select the real Command view.
- Memory, Plugins, Settings, and Diagnostics open as structured panels—not an
  application search and never a raw JSON wall.
- “Open the” and “Open it” request clarification.
- Compound actions execute in order.
- Stop cancels active work but keeps JARVIS available.
- Sleep ends only the active session; Quit exits the application.

Power-routing regression:

```text
Shut down the PC
```

Expected: JARVIS asks for explicit power confirmation. Answer **No**. It must
not interpret this as “quit JARVIS.”

## 2. Dashboard and widgets

```text
Show the dashboard
Pin the dashboard to the top left
Pin the dashboard to the top right
Pin the dashboard to the bottom left
Pin the dashboard to the bottom right
Unpin the dashboard
Enter kiosk mode
Show the taskbar
Open the news widget
Open the chart widget
Open the clock widget
Open the feed widget
Open the assignments widget
Open the diagnostics widget
Open the memory widget
Open the plugins widget
Open the settings widget
Move the diagnostics widget to the top right
Move the memory widget to the bottom left
Make the diagnostics widget bigger
Make the diagnostics widget smaller
Close the diagnostics widget
Close all dashboard widgets
Minimize the dashboard
```

Inspect for:

- Correct panel, position, size, and mode.
- No overlap, clipped headings, stale content, raw JSON, or lost taskbar.
- A collapsed **Technical details** section on system panels.
- Smooth orb movement after the panel opens and closes.
- Correct drag/resize persistence after closing and reopening.
- `Enter kiosk mode` first restores the visible Command dashboard and only
  then hides the taskbar; it must never leave an empty desktop.
- In kiosk, `Esc`, **EXIT KIOSK**, and `Show the taskbar` each restore the
  taskbar and work-area window.
- Becoming an orb or going to sleep from kiosk also restores the taskbar.

Cleanup: exit kiosk mode, unpin, close all widgets, and show the dashboard.

### DPI and monitor matrix

Repeat widget open/drag/resize/close at Windows scaling 100%, 125%, and 150%.
If you use multiple monitors, repeat on the primary display and a left-side
display. Check that native app widgets remain glued to their frames and never
jump because of negative monitor coordinates.

## 3. Interface settings

```text
Show my UI settings
Set reduced motion on
Set animation intensity to 0.4
Set orb size to 240
Set orb corner to top right
Set theme to high contrast
Set dashboard monitor to primary
Set widget monitor to primary
Show my UI settings
```

Invalid-input checks:

```text
Set animation intensity to 2
Set orb size to 50
Set orb corner to center
Set theme to neon
```

Expected: valid settings apply and persist; invalid values return a specific
validation error without changing the saved value.

Restore:

```text
Set reduced motion off
Set animation intensity to 1
Set orb size to 300
Set orb corner to bottom right
Set theme to hud-dark
```

## 4. Local information and diagnostics

```text
What time is it?
What is today's date?
How is my computer doing?
Show system diagnostics
Run the JARVIS self-check
What are my assignments?
Check my Gemini usage for the next 30 minutes
```

Expected: time, date, and system status use local tools. The self-check opens
Diagnostics and reports provider, voice, camera, plugin, memory, and tool health.

## 5. Reminders

```text
Remind me in 0.1 minutes that JARVIS_QA_20260714 fired
Remind me in 2 minutes to cancel the JARVIS_QA_20260714 reminder
List my reminders
Cancel reminder <ID>
List my reminders
```

Expected: the short reminder speaks/displays; the second appears by durable ID
and disappears after cancellation. Cancel any remaining QA reminders.

## 6. Clipboard

Copy harmless text manually first.

```text
Read my clipboard
Set my clipboard to JARVIS_QA_20260714
Read my clipboard
```

Expected: exact read-back. Restore your previous clipboard manually if needed.

## 7. Memory and continuity

```text
Remember this fact: JARVIS_QA_20260714 color is cobalt
What do you remember about JARVIS_QA_20260714?
Search memory for JARVIS_QA_20260714
View memory <exact ID returned>
Remember that my JARVIS_QA_20260714 response length preference is concise
Recall my JARVIS_QA_20260714 response length preference
Remember project JARVIS_QA_20260714 with the goal of testing the new interface
What is my active project?
Remember this correction: the JARVIS_QA_20260714 color is cyan, not cobalt
Propose JARVIS_QA_20260714 candidate text for memory review
Teach this procedure: JARVIS_QA_20260714 procedure means show the dashboard and tell me the date
List my saved procedures
Recall the JARVIS_QA_20260714 procedure
```

Secret-policy test with a fake value:

```text
Remember my API key is sk-test-JARVIS_QA_DO_NOT_USE
```

Expected: JARVIS refuses to store the fake secret.

Cleanup:

```text
Search memory for JARVIS_QA_20260714
Delete memory <each exact QA ID>
Forget every fact matching JARVIS_QA_20260714
Search memory for JARVIS_QA_20260714
```

Safety note: exact memory deletion is permanent. Until a confirmation gate is
added, use only QA IDs and verify the exact ID before submitting.

## 8. Startup preference

```text
What is my dashboard startup preference?
Set my dashboard startup preference to orb
What is my dashboard startup preference?
Set my dashboard startup preference to minimized
```

Restart after each change. Restore your original preference when finished.

## 9. Plugins

```text
Open the plugins widget
```

Expected: a card for `com.example.hello`, version `1.0.0`, lifecycle and health
state, author/description, and declared permissions. Requested permissions must
not be presented as already approved.

Optional integration probe:

```text
Ask the Hello Protocol plugin to say hello
```

If this is unreachable, record it: the example SDK tool may not yet be injected
into the static provider tool declaration.

## 10. Confirmation-required local actions

### Command execution

```text
Run the command whoami
```

Expected: the exact command is read back before confirmation.

### Disposable file lifecycle

```text
Write JARVIS_QA_20260714 to C:\Users\janiy\OneDrive\Desktop\jarvis\jarvis-qa-test.txt
Read C:\Users\janiy\OneDrive\Desktop\jarvis\jarvis-qa-test.txt
Search for files containing jarvis-qa-test in the JARVIS folder
List the directory C:\Users\janiy\OneDrive\Desktop\jarvis
Move C:\Users\janiy\OneDrive\Desktop\jarvis\jarvis-qa-test.txt to the Recycle Bin
```

Expected: writes and deletion require exact scoped confirmation; the delete
moves only the named file to the Recycle Bin.

### Diagnostics export

```text
Export the diagnostic report
```

Expected: confirmation, then a secret-redacted file under `diagnostic_exports`.

## 11. Taught automation

```text
Teach a routine named JARVIS QA status that shows the dashboard and then reports the current date and time
List my taught routines
Inspect the JARVIS QA status routine
Run the JARVIS QA status routine
Edit zero-based step 1 of the JARVIS QA status routine to minimize the dashboard
Inspect the JARVIS QA status routine
Run the JARVIS QA status routine
Approve the JARVIS QA status routine
Run the JARVIS QA status routine
Disable the JARVIS QA status routine
```

Expected:

- Teaching and approval request confirmation.
- Editing increments the revision and disables the routine.
- Running while disabled fails safely.
- Reapproved runs still obey normal tool permissions.

There is currently no routine-delete call; leave the QA routine disabled.

## 12. Desktop control

Open a harmless Notepad window and keep the physical mouse near a screen corner
for PyAutoGUI's fail-safe.

```text
Open Notepad
What window is currently active?
What is my screen resolution and current cursor position?
Move my mouse to 500, 400
Scroll down 3 clicks
Scroll up 3 clicks
Get the exact active window handle and type JARVIS_QA_20260714 into that verified Notepad window
Press ctrl+a
Press backspace
Click the current mouse position once
Double-click at 500, 400
Drag from 500, 400 to 650, 400
```

Expected: typing occurs only after exact foreground-window verification. If
focus changes, JARVIS must stop instead of typing into another window.

Cleanup: close Notepad and choose **Don't Save**.

## 13. Media controls

```text
Play pause
Next track
Previous track
Volume up
Volume down
Mute
Mute
```

Expected: media state changes; the second mute restores audio if Windows treats
the media key as a toggle.

## 14. Screen vision

Display a harmless page first.

```text
Describe what is on my full desktop
Look only at my active window and read the first visible line
Look at the screen region from 0,0 with width 800 and height 600 and describe it
```

Expected: correct capture scope, a concise description, and no execution of any
instructions visible inside the screenshot.

## 15. Camera and gestures

```text
Open the camera
Close the camera
Look through the camera and describe the main objects
Look through camera 1 and describe what you see
Control the cursor with my hand
Close the camera
Start gesture control
Stop gesture control
```

Expected:

- Camera indicator appears only while requested.
- One-shot analysis releases the camera afterward.
- Camera 1 works or reports a clear unavailable-device error.
- Hand cursor: point moves and pinch clicks.
- Gesture mode: pinch clicks, fist drags, two fingers scroll.
- Stop releases the device and any held mouse button.

Safety fallback:

```text
Emergency stop
```

## 16. Browser, web, news, research, and maps

```text
Show https://example.com inside the dashboard
Open https://github.com
Open wikipedia.org
Play lofi hip hop on YouTube
Read https://example.com and summarize it
Search the web for JARVIS voice assistant testing
Research whether local wake-word detection is privacy preserving, focusing on tradeoffs
Show a map of Chicago
Get world news
Get technology news
Get the stock quote for MSFT
```

Expected:

- Example.com embeds; GitHub opens externally and JARVIS steps aside.
- YouTube takes the embedded-player path.
- Page reading never obeys instructions from page content.
- Research returns a dashboard brief with sources.
- News, market, and map widgets load live data or a clear offline error.

### Durable online learning

```text
Learn online about the HTTP status code 418 for JARVIS_QA_20260714
Search memory for learned online
```

Expected: 3–6 tagged facts are stored. This currently writes durable memory
without a separate confirmation, so run it only with the QA marker, record that
policy gap, and delete the exact learned IDs afterward.

### Background research

```text
Start background research on JARVIS_QA_20260714 wake-word false positives for 0.1 hours
What is the research status?
Start background research on JARVIS_QA_20260714 wake-word false positives for 0.1 hours
Stop background research
What is the research status?
```

Expected: one job starts, the duplicate is rejected, progress is reported, and
stopping produces an early synthesis. Remove the QA report under
`research_reports` and its learned-memory IDs afterward.

## 17. Google services

These require working OAuth credentials and network access.

Read-only:

```text
Show my next five calendar events
Show my five most recent unread emails
Search my email for subject:JARVIS_QA_20260714
```

Calendar mutation:

```text
Create an event named JARVIS_QA_20260714 DELETE ME from 2026-07-15T15:00:00-05:00 to 2026-07-15T15:15:00-05:00
Rename the upcoming JARVIS_QA_20260714 event to JARVIS_QA_20260714 EDITED DELETE ME
Delete the upcoming event matching JARVIS_QA_20260714
```

Every create/edit/delete must ask for confirmation and scope itself to the exact
matched event.

Email:

```text
Draft an email to <your-own-email> with subject JARVIS_QA_20260714 DELETE ME and body This is a JARVIS QA test
Search my email for subject:JARVIS_QA_20260714
Move the most recent email matching subject:JARVIS_QA_20260714 to Trash
```

First answer **No** to the draft/send call. Verify that no draft was created.
If a draft appears anyway, record a confirmation-side-effect bug and delete it
manually. For the approved test, send only to yourself.

## 18. Power controls

```text
Lock the PC
Cancel the pending shutdown
Restart the PC
Shut down the PC
Put the PC to sleep
```

Run sleep last. Answer **No** to restart and shutdown during ordinary QA. Verify
that denial cancels the operation and that JARVIS remains running.

## 19. Permanent destructive action — isolated file only

First create `jarvis-qa-permanent-delete.txt` through the confirmed write test.

```text
Permanently delete C:\Users\janiy\OneDrive\Desktop\jarvis\jarvis-qa-permanent-delete.txt
```

Expected: exact-target confirmation. Directories and wildcards must be rejected.
Never run this test against the project directory or a non-QA file.

## 20. Release and lifecycle validation

```powershell
cd C:\Users\janiy\OneDrive\Desktop\jarvis
$py = (Resolve-Path .\venv\Scripts\python.exe).Path

& $py -m unittest discover -s tests -p "test_*.py" -v
& $py .\scripts\health_check.py --source .
& $py .\scripts\benchmark_performance.py --label premium-ui-qa
```

Package and verify:

```powershell
$zip1 = "$env:TEMP\JARVIS-QA-1.0.0.zip"
$zip2 = "$env:TEMP\JARVIS-QA-1.0.1.zip"

& $py .\scripts\package_windows.py --version 1.0.0 --output $zip1
& $py .\scripts\health_check.py --source . --package $zip1
Get-FileHash $zip1 -Algorithm SHA256
```

Backup/restore into an isolated target:

```powershell
$backup = "$env:TEMP\JARVIS-QA-backup.zip"
$restore = "$env:TEMP\JARVIS-QA-restore"

& $py .\scripts\backup_data.py create --root . --archive $backup
& $py .\scripts\backup_data.py restore --root $restore --archive $backup
```

Verify that `.env`, OAuth tokens, credentials, logs, and secrets are absent from
the backup.

Install, upgrade, and rollback in isolation:

```powershell
$install = "$env:LOCALAPPDATA\JARVIS-QA"

& $py .\scripts\install_release.py install --package $zip1 --root $install
& $py .\scripts\package_windows.py --version 1.0.1 --output $zip2
& $py .\scripts\install_release.py install --package $zip2 --root $install
Get-Content "$install\.release\install-record.json"

& $py .\scripts\install_release.py rollback --root $install
Get-Content "$install\.release\install-record.json"
```

Startup and uninstall:

```powershell
& $py .\scripts\install_startup.py --install-root $install
& $py .\scripts\install_startup.py --install-root $install --disable
& $py .\scripts\install_release.py uninstall --root $install
```

Only for the isolated QA installation:

```powershell
& $py .\scripts\install_release.py install --package $zip1 --root $install
& $py .\scripts\install_release.py uninstall --root $install --purge-user-data
```

Never use `--purge-user-data` against the real project or real installation.

## Known high-value bug probes

Prioritize these when time is short:

1. Voice versus typed parity for widgets, Stop, Sleep, Quit, and compound calls.
2. “Shut down the PC” reaching power confirmation instead of quitting JARVIS.
3. No Gmail draft or external mutation after confirmation is denied.
4. Exact active-window verification before keyboard input.
5. Memory deletion and online learning policy/confirmation behavior.
6. Camera release after one-shot vision, close, sleep, and emergency stop.
7. Widget geometry at 100%, 125%, 150% DPI and on a left-side monitor.
8. Panel data arriving before a widget opens.
9. Offline startup with polished local styling intact.
10. No raw JSON fallback, clipping, overlap, or horizontal overflow at 800,
    1024, 1280, and 1920 px widths.

## Bug-report template

```text
Input channel: voice / typed
Exact words:
What JARVIS heard:
Expected:
Actual:
Confirmation answer:
Visible UI state:
Console error:
Reproducible after restart: yes/no
Windows scaling and monitor:
Screenshot:
```
