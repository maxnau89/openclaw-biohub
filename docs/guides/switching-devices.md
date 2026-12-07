# Switching devices without losing your history

This guide is for anyone moving from one wearable to another (Oura to
Garmin, WHOOP to Apple Watch, Garmin to WHOOP, and so on). Your old
data stays in biohub; new days come from the new device, and the
dashboard shows one continuous history with a marker where you switched.

For the WHOOP to OpenStrap case, see the more specific
[WHOOP → OpenStrap guide](whoop-to-openstrap.md).

## 1. Export the old device's history while it still syncs

Run a full sync of the old device before its account, membership or
API access ends, for example `biohub sync whoop`. Then open the
dashboard and check the date range: the first and last days should match
your account. History you did not pull before the switch cannot be
recovered later.

## 2. Wear both devices for at least 4 nights

biohub Recovery (see below) needs 4 days of baseline from the new
device before it can score a day. If you wear both devices for at least
4 nights before you stop using the old one, the new device's baseline is
ready on day one and the recovery line has no gap. If you can't, the
line simply resumes after the first 4 days on the new device.

## 3. Connect the new device

```bash
biohub connect <new-device>
biohub sync <new-device>
```

Use the adapter slug, for example `garmin`, `oura`, `fitbit` or
`apple-health`. See the adapter list in the [README](../../README.md).

## 4. What the marker and "biohub Recovery v1" mean

**Marker.** Charts show a vertical marker such as "WHOOP → Garmin" on
the day the primary source changed. Several switches (A → B → C) each
get their own marker, and tooltips show which source a point came from.

**biohub Recovery v1.** Only WHOOP, Oura and OpenStrap write their own
recovery score. Garmin, Fitbit and Apple Health do not, so a switch to
one of them would end the recovery chart. In that case the dashboard
shows biohub's own 0-100 score for your whole history, so both sides of
the switch use the same method:

- Each day's HRV (log scale), resting heart rate (lower is better) and
  sleep duration are compared with that device's own last 30 days.
- HRV counts 50%, resting heart rate 30%, sleep 20%. A typical day for
  you scores around 50; clearly better than usual scores higher.
- Baselines are per device. Devices measure HRV and heart rate
  differently, so absolute values are never compared across devices.
- A day needs HRV and resting heart rate, and at least 4 baseline days.

A Vendor / biohub toggle on the recovery card switches between the
device's own scores and biohub Recovery. It is a trend score from your
own data, not a WHOOP or Oura score and not medical advice.

## 5. Using two devices at once

When several devices report the same day, the dashboard picks one
primary source per day: the better-ranked device stays primary while
you wear both. A switch (and its marker) only shows once the old device
has been silent for 3 days or more; shorter sync or charging gaps are
bridged. If another device fills in for less than a week and then the
old one comes back (a trip, a few days on the charger), that stretch is
absorbed: no markers, and the missing days of the old device stay empty.

If the new device has no recovery score of its own (Garmin, Fitbit,
Apple Health), the recovery display switches to biohub Recovery once
that device has been primary for a week. History from before your first
device with its own score (for example Apple Health HRV before WHOOP)
does not switch the display.

The default order is:

```
whoop, oura, openstrap, garmin, fitbit, apple-health, libre
```

Override it with a comma-separated list of adapter slugs in the
environment where the dashboard runs:

```bash
BIOHUB_SOURCE_PRIORITY=garmin,whoop
```

Listed sources come first, in that order; unlisted ones follow in the
default order.

## 6. What does not carry over

- **Strain** for devices that have none: those days stay empty, and the
  marker explains why.
- **Workouts:** only OpenStrap continues the workout list and sleep
  detail after a switch. For other devices the workout list ends at the
  switch.
- **Bio Age:** heart-rate-zone and strength markers, and the WHOOP
  pattern engine, are not computed for other devices.
- **Coach and insights** (Python side) do not use biohub Recovery; it
  is dashboard-only.

## Try it with demo data

```bash
python3 fixtures/seed.py --scenario device-switch
```

This seeds WHOOP for 120 days, then Garmin for 60 days up to today, with
a 5-day overlap.
