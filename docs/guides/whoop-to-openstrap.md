# Switching from WHOOP to OpenStrap Edge

This guide is for self-hosters who are leaving their WHOOP membership and
want to keep their biohub history continuous. Your WHOOP data stays; new
days come from [OpenStrap Edge](https://github.com/OpenStrap/edge)
(AGPL-3.0), an open-source app that reads the band directly.

> **Experimental.** The `openstrap` adapter is built from Edge's export
> formats and tested against fixtures only. It has not been validated on
> a real device yet. Reports are welcome (label `device-validation`).

## 1. Before your WHOOP membership ends

Pull your full WHOOP history while the API still works.

1. Run `biohub sync whoop` with full history (see the WHOOP adapter
   setup in the [README](../../README.md)).
2. Open the dashboard and check the date range: the first and last days
   should match your WHOOP account.

The dashboard sets the switch date to the day after your last scored
WHOOP recovery, so a complete WHOOP history makes the switch land on the
right day. The switch only appears once WHOOP has been silent for at
least 3 days while OpenStrap has scored days; a WHOOP sync that is just
a day or two behind is not treated as a switch.

## 2. Check your firmware first

WHOOP 5.0 and MG bands on firmware 50.43.x or later require a
WHOOP-signed membership token before they release data. After your
membership ends, OpenStrap may not be able to read the band. The WHOOP
4.0 is not affected. Details and current status:
[OpenStrap/edge#673](https://github.com/OpenStrap/edge/issues/673).

There is no known workaround, and this guide does not give one. If you
have a 5.0/MG, check that issue before you cancel.

## 3. Set up OpenStrap Edge exports

Pick one:

- **Auto-backup (recommended).** In Edge, turn on auto-backup, leave it
  **unencrypted**, and point it at a folder that syncs to the machine
  running biohub (Syncthing, iCloud Drive, Dropbox, ...). Edge writes
  `openstrap-YYYYMMDD-HHMMSS.db` (or `.db.gz`).
- **CSV export.** Export from Edge into the same folder. Files are named
  `openstrap_<set>_<epochMillis>.csv`. biohub reads only the `daily`,
  `workouts`, `sleep` and `metrics` sets; other Edge CSVs (journal,
  labs, nutrition, heart_rate) are skipped.

Every export is a full snapshot. A newer file replaces an older one for
the dates it covers, so re-exporting is safe.

## 4. Connect and sync

1. `biohub connect openstrap`
2. Enter the watch folder (default `~/biohub-inbox/openstrap`) and your
   IANA time zone, for example `Europe/Berlin`.
3. `biohub sync openstrap`

Run the sync again whenever a new export lands in the folder.

## 5. What changes at the switch

- The dashboard sets one switch date: the day after your last scored
  WHOOP recovery. Charts show a **WHOOP → OpenStrap** marker there.
- Scores (recovery, strain, sleep) come only from WHOOP before the
  switch and only from OpenStrap after it. Tooltips show the source of
  each point. Averages cover only the current source.
- Steps and calories still fill from any source.
- Bedtime/waketime and respiratory rate continue from OpenStrap's sleep
  and daily data after the switch.
- History from a source you used before WHOOP (for example Oura) keeps
  its own scores for the days before your first WHOOP recovery.
- OpenStrap's readiness (0-100) maps to recovery, strain (0-21) to
  strain, plus sleep efficiency in %. Strain uses the same range as
  WHOOP but Edge's own algorithm, not WHOOP's maths. **Compare trends
  across the switch, not absolute levels.**
- Days that Edge itself imported from a vendor (source `whoop_export` or
  `cloud_v2`) are skipped, so WHOOP days are not counted twice.

Note for all multi-source users: score fields are no longer filled from
other sources. For example, Apple Health HRV no longer fills a missing
WHOOP recovery day.

## 6. Limits

- **Encrypted Edge backups are not supported.** They are skipped with a
  message; turn encryption off for the sync folder.
- **No SpO2 from the band:** the band itself doesn't measure SpO₂;
  values only appear for days Edge imported from WHOOP, which biohub
  skips. No skin temperature in °C either (Edge only provides a
  z-score, which is not imported).
- **Corrupt backups** (for example a half-synced `.db.gz`) are skipped
  for good with a message; newer backups in the folder are still read.
- **Bio Age:** heart-rate-zone and strength markers show as "missing"
  after the switch for now. OpenStrap per-workout zones are already
  stored for a later port.

For switches between other devices, see the generic
[switching guide](switching-devices.md).
