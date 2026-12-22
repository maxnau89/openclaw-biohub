# Clawscan note — biohub v0.9.0

Mostly read-only adapter between an LLM agent and the user's local SQLite
health DBs. **No network I/O, no credential handling, no dynamic
execution.** Almost every action the skill instructs the agent to run
is a `SELECT` against `$OPENCLAW_BIOHUB_HOME/data/health.db`. Since
v0.8 there is one narrow write path: the daily check-in (see below).

## Threat model

| Capability | Status | Note |
|---|---|---|
| Network access | None | All data is local SQLite. |
| Credentials | None | OAuth tokens for adapters (WHOOP/Oura/Fitbit/Garmin) + the Libre/Apple-Health/OpenStrap watch-folder paths (no OAuth) are written by the separate `biohub` CLI — out of this skill's surface. |
| Dynamic exec | None | No `eval`, `exec`, `pickle.loads`, `Function(...)`. |
| File writes | The skill tells the agent to record the user's own check-in answers via the `biohub` CLI (`biohub checkin confirm\|set`, and `biohub experiment extend` only after the user says yes). These write to the user's local `health.db` only. It suggests an optional workspace-local `memory/` directory; never writes biometric data into shipped files. |
| Shell shown | `sqlite3 "$HEALTH_DB" "SELECT ..."` plus the `biohub checkin` / `biohub experiment` CLI calls above. The only user-derived argument is a callback date, which the skill requires to match `^\d{4}-\d{2}-\d{2}$` before use. |
| Domain | Health / biometrics — see below. |

## What a scanner may flag, and why it's expected

1. **OAuth / API names: WHOOP, Oura, Fitbit, Garmin, Apple Health.**
   The skill *describes* these adapters and tells the agent to suggest
   `biohub connect <slug>` to the user (including when switching
   devices; v0.7 adds any-device switching and a dashboard-only biohub
   Recovery score). OpenStrap is not OAuth: it reads a local watch
   folder. The skill never calls any of them. All network I/O lives in
   the `biohub` Python CLI, not here.
2. **Shell blocks in code samples.** SKILL.md contains
   `sqlite3 "$HEALTH_DB" "..."` recipes. These are documentation shown
   to the agent — not parameterized injection points. All queries are
   literal `SELECT`s; nothing user-controlled gets concatenated.
3. **Env-var references** (`$OPENCLAW_BIOHUB_HOME`, `$HEALTH_DB_PATH`).
   Path locators only. The skill never reads env vars holding secrets.
4. **"credentials" / "secrets" strings.** Appear in defensive guidance
   ("never write biometric data into public files"). The skill is the
   consumer of that guidance, not a secret-handler.
5. **Medical / health language.** Personal-biometrics domain (HRV,
   body fat %, blood markers, glucose, biological age, illustrative
   hormone simulator). **Not medical
   software**; disclaimer is in SKILL.md and pinned at
   https://github.com/maxnau89/openclaw-biohub/blob/main/DISCLAIMER.md.
6. **Writes via the `biohub` CLI (v0.8).** The daily check-in flow
   runs `biohub checkin confirm --date <date> --channel button` when the
   user taps "✓ Passt", and `biohub experiment extend <ID>` only on the
   user's explicit yes. Both change rows in the user's own local
   `health.db` (check-in answers, `supplement_log`, experiment
   schedule) and nothing else. The Telegram Mini App and its
   `initData` verification live in the dashboard, not in this skill.
7. **A localhost HTTP listener** (`adapters.apple_health.receiver`, for
   the Health Auto Export iOS app) exists in the backing software. It is
   part of the `biohub` package, **not this skill** — the skill never
   starts it, binds no port, and opens no socket. It binds 127.0.0.1 with
   bearer-token auth by default. Same boundary as the OAuth adapters:
   documented here, invoked only by the CLI.

## Health-data handling

Biometrics live in **local SQLite files** under
`$OPENCLAW_BIOHUB_HOME/data/`. They never leave the user's machine
via this skill — the agent reads them in-process and discusses them
with the user. SKILL.md explicitly instructs the agent to never write
user-identifying biometric data into files that get committed to a
public repo or shipped with a ClawHub install.

If the host's LLM provider sends prompt context to a remote model
(Claude API, OpenAI API, etc.), the data crosses the network there —
that's the host's chosen-provider responsibility, not the skill's.
The skill itself is a strictly local consumer.

## Provenance

| | |
|---|---|
| Repo | https://github.com/maxnau89/openclaw-biohub |
| License | MIT (skill + backing software) |
| Tests | 393 Python + 162 dashboard, all green |
| Release | https://github.com/maxnau89/openclaw-biohub/releases/tag/v0.9.0 |
| CI | https://github.com/maxnau89/openclaw-biohub/actions |
| Maintainer | github.com/maxnau89 |
