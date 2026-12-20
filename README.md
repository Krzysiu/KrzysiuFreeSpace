# KrzysiuFreeSpace 0.3.1

<img src="assets/icon.svg" width="88" alt="KrzysiuFreeSpace icon">

A small Windows app that gives you live feedback while cleaning up your drives.
Watch your progress on a chart instead of repeatedly checking free space in Explorer.

By default, files moved to the **Recycle Bin count towards cleanup progress** on
the drive they came from. You can see how much you have sorted out without
emptying the bin just to make the numbers change. Those files remain recoverable
until you decide to delete them permanently.

For example: with 5 GiB actually free on D, moving 1 GiB from D to the Recycle Bin
makes the logged total about 6 GiB. Actual free space is still about 5 GiB, and
the tooltip shows the difference. Recycling a file from C does not affect D.

Useful for clearing a downloads folder, sorting old projects, or working through
a backlog of files. Add a marker before a cleanup round to track its gains, or
use ignored folders as a staging area. The app can keep logging in the system
tray and restore your previous session later. It never deletes files for you.

[GitHub project](https://github.com/Krzysiu/KrzysiuFreeSpace) ·
[Author](https://github.com/Krzysiu) ·
[Buy Me a Coffee](https://buymeacoffee.com/krzysiunet)

## Screenshots

**Light theme · Drive selection and alert settings**

The balloon marks a rise, the weight a drop, and the blue bin a Recycle Bin
event. Each alert has its own icon, color, threshold and time span.

![Drive buttons and alert settings with balloon, weight and bin icons](assets/screenshot-light.png)

**Dark theme · Single drive with custom colors**

The red line shows actual free space on E. The dashed green line includes the
Recycle Bin. Hover over the chart to see the difference at a particular time.

![Drive E with custom chart colors and a tooltip showing 4.95 GiB in the bin](assets/screenshot-dark.png)

**AI disclosure:** this project was built with AI assistance (OpenAI Codex),
from Krzysiu's ideas and requirements. The code, UI, documentation and icon were
created with AI assistance.

## Run

Download [KrzysiuFreeSpace.exe](https://github.com/Krzysiu/KrzysiuFreeSpace/releases/download/v0.3.1/KrzysiuFreeSpace.exe)
for Windows x64, or extract the EXE from the [release ZIP](https://github.com/Krzysiu/KrzysiuFreeSpace/releases/download/v0.3.1/KrzysiuFreeSpace-0.3.1-windows-x64.zip).
Run it directly without installing Python. Optional custom icons go in an icons folder next to the executable.

### Run from source

Requires **Windows 10/11**, **Python 3.10+** and **PySide6**.

```powershell
python -m pip install -r requirements.txt
python KrzysiuFreeSpace.pyw
```

Or double-click `Start.bat`.
The app does not require administrator access. Use your normal Windows account
so the Recycle Bin belongs to the user whose cleanup you are tracking.

## How it works

- Toggle drive buttons at the top. Each active drive gets its own chart, stacked
  vertically with horizontal dividers. Drag the dividers to resize panels.
  For many drives, scroll vertically.
- The solid line shows actual free space. The dashed line adds the Recycle Bin
  and any ignored folders. The lines overlap when the excluded size is zero.
- The chart fills the available width from the first readings and scrolls once
  the window is full. It advances with each new reading. Change the default one-hour window
  in Settings (1–1,440 minutes). Reset charts starts new sessions and markers
  for all active drives without deleting previous readings.
- Hover over a chart to see when a reading was taken, the logged total, the value
  without the Recycle Bin, actual free space, ignored folders and marker change.
- The first successful reading creates a marker. **Add marker** sets a fresh
  baseline at the next successful reading on every active drive. The header
  shows gains in green and losses in red; dashed lines show marker positions.
- Readings are taken every **5 seconds** by default. Change the interval in
  **Settings**. Long folder scans finish before the next scan starts on that
  drive; other drives are measured independently.
- Clicking X asks **“Do you want to hide application to the tray?”**. Choose
  **Save as default** to remember your answer. Settings lets you change it later.
  Hiding keeps monitoring active. Click the tray icon to restore the window, or
  right-click for Show window, Add marker, Settings, About and Quit. If Windows has no
  system tray, X exits instead of hiding an unreachable window.

## Settings

**General:** measurement interval, Recycle Bin monitoring (on by default),
rolling window, drive list refresh, light/dark theme and close behavior.

**Extremes alerts** marks the first reading that reaches the threshold within
the chosen number of measurement intervals. Each alert defaults to 500 MiB over 20 ticks. At 3 seconds per tick, 20 ticks span a minute.
A sustained threshold crossing gets one marker until the condition clears.

- Green balloon and red weight track gains and losses in the logged total.
- A blue bin marks a decrease in Recycle Bin size accompanied by a gain in
  actual free space. This is an estimate based on readings. Partial emptying
  can also trigger it. Monitoring the bin must be enabled.

Customize each alert independently or reset all three to defaults. Add SVG,
PNG or ICO files to the icons folder and reopen Settings to select them.
Icons are tinted with the chosen alert color. Changing thresholds recalculates
alerts from the available readings.

**Ignore folders:** add folders whose contents should count as free space, just
like the Recycle Bin. `C:\junk` affects C only, never D. Nothing is deleted or
moved. Overlapping folders and hard links within the selected folder set are not
counted twice. Symlinks, junctions and other reparse points are skipped. Drive
roots and the Recycle Bin's system folder cannot be added. Missing paths count
as empty; access errors fail that reading instead of saving an incomplete total.

**Colors:** customize each drive's chart background, line/button color and the
accent used for Recycle Bin and ignored-folder details. Light and dark themes
have separate overrides. Automatic colors give C a red accent, D blue, and so
on, with softly tinted chart backgrounds. The header shows the logged total.
Hover to inspect actual space, the Recycle Bin and ignored folders.

## Sessions and data

Every successful reading is saved to a local SQLite database:

```text
%LOCALAPPDATA%\DiskSpaceLogger\history.sqlite3
```

The location is retained from version 0.1 so existing data can be imported
without moving it. Legacy readings are imported once; the old table is retained.
Back up this file to keep your history and settings. It is not part of the repository.

Under Settings → General → Previous session, choose Ask every time (default),
Always restore or Always start fresh. The prompt appears only when history exists.
The first successful reading on each drive sets the baseline for a new session.
The change is zero until a later reading differs from that baseline.

Settings → General → Language currently offers English (United States), en_US.
The interface catalog is in locale/en_US.json. Language selection applies on startup.
Restoring resumes the latest compatible session and markers for each drive.
Turning a drive off pauses new measurements for it; turning
it back on continues its current session. The app measures only while running,
including while hidden in the tray.

Changing the Recycle Bin option or a drive's ignored folders starts a new session
for affected drives, so a settings change cannot look like cleanup progress.
Previous sessions remain in the database; this version has no session browser.
Only the rolling window is visible. All readings remain saved in the database.
Long gaps are shown as breaks and reset alert comparisons.
A different physical disk with the same letter shares that letter's history.

## What the numbers mean

Sizes use binary units: **1 KiB = 1024 bytes**, **1 GiB = 1024³ bytes**. This matches
the scale Windows commonly displays, with the correct unit names. Small values
stay readable (`298 B`, `2 KiB`); zero is `0 B`, not `0.000 GB`.

The Recycle Bin is queried for the current user and the selected local drive.
Network drives and optical media are not listed. The logged total is a cleanup
indicator, not a promise that those bytes are already available for new files.
Ignored files and Recycle Bin contents use logical sizes, which can differ from
allocated space due to compression, sparse files or filesystem overhead. Scans
are not atomic snapshots: files can change while being measured. The app never
empties the Recycle Bin or deletes ignored files.

## Logo

The editable logo is `assets/icon.svg`; PNG and multi-size ICO exports are
included. `python build_icon.py` regenerates them using Qt.

## Development

```powershell
python -m unittest discover -s . -p "test_*.py" -v
```

Core tests cover folder accounting, drive isolation, session restore, markers,
legacy import and formatting. UI tests use synthetic readings and do not touch
your saved history. Changes are listed in [CHANGELOG.md](CHANGELOG.md).

MIT license. See [LICENSE](LICENSE). PySide6 and Qt keep their own licenses.

## About and support

Open **About** in the window or tray menu for author, project and support links.
If you find this useful, you can [buy me a coffee](https://buymeacoffee.com/krzysiunet).
