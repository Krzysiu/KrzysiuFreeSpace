# Changelog

## 0.3.1 — 2026-12-20

- Use the first successful reading on each drive as the starting marker.
  Recover missing markers from the earliest saved reading, even outside the chart window.
- Added a Previous session setting with Ask every time, Always restore and Always start fresh.
- Moved interface text to locale/en_US.json and added a language selector.
  English (United States) is the first available language.
- Added a standalone Windows executable with bundled icons and translations.

## 0.3 — 2026-12-20

- Compare actual free space (solid line) with cleanup progress including the
  Recycle Bin and ignored folders (dashed line). Each chart has a color legend.
- New sessions use the full chart width immediately. The time window grows
  until it reaches the configured limit, one hour by default.
- Fixed the line drifting backwards between readings. The time axis now
  advances only when a new measurement arrives.
- Improved vertical axis precision so small changes on large drives are visible.
- Choose whether to resume saved sessions at startup. Reset charts starts
  fresh on active drives and keeps earlier readings in the database.
- Added rise, drop and Recycle Bin alerts. Each marks the first threshold
  crossing with a vertical dashed line and a colored icon. Configure ticks,
  MiB, color and icon independently or restore the defaults.
- Included balloon, weight and bin icons. Custom SVG, ICO and PNG files
  are loaded from the icons folder.
- Moved Refresh drives to Settings and removed the instructional footer.

## 0.2

- Standardized the entry point as KrzysiuFreeSpace.pyw and removed the Polish launcher.
- Added About with author, GitHub project and Buy Me a Coffee links.
- Explained cleanup feedback and recoverable Recycle Bin progress in the README.

- Renamed the app to KrzysiuFreeSpace and translated the interface to English.
- Added multiple active drives with stacked chart panels with horizontal dividers and drive colors.
- Simplified each chart to one line, with hover details and no redundant legend.
- Added automatic/manual markers and signed cleanup progress.
- Added optional Recycle Bin accounting and per-drive ignored folders.
- Added settings for session restore, sampling interval, themes and chart colors.
- Added tray monitoring, a close-action prompt and a remembered close preference.
- Added an original SVG logo, PNG and Windows ICO assets.
- Switched to readable binary sizes and adaptive units.
- Preserved version 0.1 data with a one-time history import.
- Added tests, build instructions and GitHub Actions tests on Windows.

## 0.1

- Initial Qt disk-space logger with per-drive history and Recycle Bin accounting.
