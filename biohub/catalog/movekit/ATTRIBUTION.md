# MoveKit exercise data

`catalog.json` is a trimmed copy of the MoveKit open exercise database
(https://github.com/movekit-dev/exercise-database), release
`v1.0.20261210`, by MoveKit (https://movekit.com), licensed under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

Changes: only slug, name, German name, aliases (English + German),
primary/secondary muscles and equipment are kept; media URLs, MET values
and descriptions are dropped. The data licence grants no rights to
MoveKit videos or posters, and biohub ships none.

Source file checksums (SHA-256) at the pinned release:

- `data/exercises.json` `e805abfb8426965731627eb0e82ba83525fb04bc71a48e5a2a887d0483d9043e`
- `data/i18n/de.json` `7ea139de2efce95be5d3b910806c1db9ac087e295eaa76177f42b18965debf45`

Regenerate with `python3 scripts/update_movekit_catalog.py --tag <release>`.

The dashboard muscle-map geometry
(`dashboard/src/components/health/muscle-map/paths.ts`) is vendored from
https://github.com/movekit-dev/muscle-map under the MIT licence (header
in that file).
