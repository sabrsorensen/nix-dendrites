# media-health: a self-healing Plex library on AtlasUponRaiden

## Problem

Plex on AtlasUponRaiden is fed by Sonarr/Radarr from a large backlog of
downloads, many of them kids' shows. Over a few days of hand-run work
(tmux windows on Atlas driving scripts synced from `~/gen_sync/backup/scripts`)
we found and fixed recurring problems:

- **Mislabelled / multi-episode releases.** Streaming-service numbering
  differs from TheTVDB/Sonarr; packs pair 2-3 stories per file under one
  number; earlier `split.py` splits put the wrong story (or half a story) in
  an episode slot. Plex plays multi-episode files badly — the user's rule is
  *no multi-episode files*: every one gets split into single episodes.
- **Samsung (Tizen 2021/2022) playback failures.** DTS/TrueHD default audio
  (Plex transcodes, plays freeze/stop early), WebVTT subtitles stored as
  `S_TEXT/WEBVTT` (unreadable by Plex's transcoder), ffmpeg-written MP4s that
  hang on black at the end (~28% of plays vs ~10% for MKV), Hi10P H.264.
- **Broken files**: won't open, no audio track, truncated.

The tooling now works (scanner, title-card checks, splitter, lossless fixer,
hardlink de-duplication, Tautulli playback analysis) but runs by hand, as
`sam`, in tmux, with API keys in `~/.config/split-tool/*.json`, and competes
with Plex for CPU/disk while people watch.

## Goal

A **self-healing library**: detect the problems we've seen before, fix the
known ones automatically with verified, lossless (or minimal) changes,
import the results through Sonarr/Radarr, and flag everything else — while
never competing with an active Plex stream.

Two deliverables in nix-dendrites:

1. `modules/services/media-health/` — the healing services on AtlasUponRaiden.
2. `modules/features/media-review/` — the review GUI and CLI tools on the
   workstations that mount the share (Kamino, ZaphodBeeblebrox, Pabu).

### Non-goals (phase 1)

- A web dashboard (phase 2; state files are designed so one can read them).
- Healing anything the tooling hasn't already proven on real files (new
  problem classes are *flagged*, never auto-fixed).
- Movies beyond in-place fixes + Radarr rescan (no movie splitting/renaming).
- Replacing Sonarr/Radarr's own logic; we call their APIs, we don't edit their DBs.

### Anti-goals (would make it a failure even if it "works")

- Destroying or overwriting a source/library file without a verified
  replacement (every change is build-to-temp → verify → atomic rename, with
  an undo record).
- Breaking seeding: library files hardlinked to downloads must be replaced by
  rename, never written in place.
- Grabbing from 1337x automatically (BTN-first; 1337x only with approval).
- Re-creating multi-episode files (never import a paired pack as-is).
- Stuttering Plex playback because of our jobs.
- Jobs left frozen if the governor dies.

## Constraints

- Broadcast-and-gate: both modules are evaluated on every host and activate
  only via `my.host.services.mediaHealth` / `my.host.features.mediaReview`.
- Secrets via sops-nix from `nix-secrets`, dotenv format, like `arr-sync` and
  `unit-failure-alerts`.
- Four *arr instances, all native NixOS services in group `media`:
  Sonarr (8989), Sonarr 4K (8990), Radarr (7878), Radarr 4K (7879). Plex and
  Tautulli are podman containers (group `media`); Gotify runs on Atlas.
- Paths derive from the existing `my.media.dataRoot` (`/AnomalyRealm/media` on
  Atlas): library `{tv_shows,4k_shows,anime,movies,4k_movies}`, downloads
  `downloads/completed/*`; one ext4 md RAID6
  (hardlinks/renames are cheap). Some folders are owned by `sonarr`/`radarr`
  with `755`.
- Workstations reach the share over CIFS at `/mnt/media` (`smb-media`), which
  caches directory listings — files created on the server can be invisible to
  a laptop's listing for a while.
- Hardware: i9-13900K (32 threads), UHD 770 (VAAPI via `intel-media-driver`,
  no system driver installed).

## Approaches considered

- **A. Shared Python package inside nix-dendrites** — *chosen*. One package,
  consumed by the Atlas service module and the workstation feature. Same
  pattern as `w3d-hub-launcher`/`sonos` packaged code. Can move to its own
  repo later without changing either module.
- B. Separate repo as a flake input (like `demlo`) — cleaner versioning, but
  every change needs an input bump; too slow while still iterating.
- C. Keep scripts in Syncthing, modules call them by path — not reproducible,
  rejected.

Permissions (user chose **A**): dedicated `media-health` system user in group
`media`; library made group-writable (Sonarr/Radarr "Set Permissions" →
`775`/`664`, group `media`, plus a one-time `chmod -R g+w` sweep). Rejected:
running as `sam` (can't heal sonarr/radarr-owned folders, ties a system
service to a login account) and root (blast radius).

Automation level (user chose **C**): **probation** — fixes and confident splits
run automatically, but *imports into Sonarr/Radarr and re-downloads wait for
approval*; after probation one option flips imports (and optionally
re-downloads) to automatic.

## Design

### Package: `media-health`

Python 3 application (stdlib only), built with `python3Packages.buildPythonApplication`
(or `writers` + a wrapper) from `modules/services/media-health/_src/`. Runtime
deps on PATH: `ffmpeg` (full, with VAAPI), `mkvtoolnix-cli`, `tesseract`,
`intel-media-driver` (passed via `LIBVA_DRIVERS_PATH`, replacing the current
`/nix/store` glob hack). The GUI entry point additionally needs `tkinter`
and `mpv`.

It's today's scripts, consolidated, with these changes:

| Today | In the package |
|---|---|
| `split_batch.py` | `media-health scan|episodes|plan|apply` (library = core) |
| `media_check.py`, `compat.py`, `endgap.py` | `media-health check` (one pass: health + Samsung compatibility + end-gap) |
| `media_fix.py` | `media-health fix` (+ new MP4→MKV remux, Hi10P→HEVC) |
| `media_dedupe.py` | `media-health dedupe` |
| `add_theme.py` | `media-health theme` (per-series config: pattern, theme end) |
| `freezes.py`, `cardsheet.py`, `sb_cards.py` | `media-health cards` (still-frame + OCR title-card detection) |
| `media_governor.py` | `media-health governor` |
| new | `media-health monitor` (Tautulli/Plex log → problems), `heal` (queue runner), `import` (Sonarr/Radarr API) |
| `split_gui.py` | `media-review` (GUI) |

Config comes from one file the module generates (`/etc/media-health/config.json`:
paths, URLs, thresholds, probation flag) plus the secrets env file. No more
hard-coded `/AnomalyRealm/...` or `~/.config/split-tool`.

### Atlas service: `modules/services/media-health/`

`my.host.services.mediaHealth` enables it; options under `my.mediaHealth.*`
(paths, Gotify URL defaulting to the local listener like `unit-failure-alerts`,
`probation` (default `true`), `autoRedownload` (default `false`), job
concurrency, governor idle minutes).

User/group: `media-health` system user, primary group `media`; `StateDirectory`
for local state; the shared store stays on the share at
`/AnomalyRealm/media/downloads/split/.splitdb` (and `split-library`) so
in-flight work carries over and laptops can read it.

Units (all `Nice=15`, `IOSchedulingClass=idle`, `SupplementaryGroups=render`
for VAAPI):

| Unit | Kind | Does |
|---|---|---|
| `media-health-governor` | long-running service | polls Tautulli every 30 s; SIGSTOPs all `media-health-*` job cgroups while anyone streams, SIGCONTs after 5 idle min; resumes everything on start/stop. Uses the units' cgroups (`systemctl freeze/thaw`) instead of process-pattern matching. |
| `media-health-scan` | timer (nightly 02:00) + oneshot | incremental scan of new/changed downloads; Sonarr title matching; analysis |
| `media-health-check` | timer (nightly) + oneshot | incremental health/compat/end-gap check of new/changed library files |
| `media-health-monitor` | timer (every 15 min) | Tautulli history + Plex log → playback problems (hangs at end, early stops during transcode, errors) tied to files |
| `media-health-heal` | timer (every 10 min) | runs the priority queue (below) when no one is streaming |
| `media-health-splitter` | long-running service | today's `apply --watch` for downloads and library stores |

Healing queue — every problem gets a record `{file, class, evidence, priority,
state}` in the store; priority = playback failure in last 7 days (highest) >
watched series > rest; ties broken by age. Known classes and their healing:

| Class | Healing | Automatic in probation? |
|---|---|---|
| DTS/TrueHD default audio | add AC3 default (or promote existing AC3/E-AC3) | yes |
| WebVTT subtitles | convert to SRT | yes |
| ffmpeg-made MP4 (end hang) | remux to MKV, then Sonarr/Radarr rescan | yes |
| Hi10P H.264 | VAAPI HEVC 10-bit re-encode | yes |
| multi-episode file, confident split | split (title-card verified) → stage for import | split yes, **import needs approval** |
| multi-episode, uncertain | review GUI | no |
| wrong episode in slot (title card mismatch) | rename/re-split → stage for import | **approval** |
| broken file / bad old split, no source | Sonarr search, BTN only | **approval** (unless `autoRedownload`) |
| playback problem with unknown cause | flag + Gotify | no |
| new download pack that pairs stories | stop Sonarr auto-import (queue remove, keep in client) → split pipeline | yes |

Imports use Sonarr's `ManualImport` API (on whichever of Sonarr / Sonarr 4K owns
the series) with explicit series/episode IDs and replace the existing file;
Radarr / Radarr 4K get `RescanMovie` after in-place fixes. The instance for a
file is chosen by which one's root folders contain it.
Every import is verified afterwards (Sonarr reports the new file on the
episode; the old multi-episode file is gone).

Notifications (Gotify): immediate for playback failures and anything needing
approval; a daily digest of what healed; failures of the units themselves are
already covered by `unit-failure-alerts`.

### Secrets

`nix-secrets/env_files/media-health.env` (dotenv): `SONARR_API_KEY`,
`SONARR4K_API_KEY`, `RADARR_API_KEY`, `RADARR4K_API_KEY`, `TAUTULLI_API_KEY`,
`GOTIFY_TOKEN`, plus a
`.sops.yaml` creation rule encrypting to AtlasUponRaiden (and the workstations
that edit secrets). URLs come from Nix config (localhost ports), not secrets.
The workstations need no keys: Sonarr lookups move to Atlas.

### Workstation feature: `modules/features/media-review/`

`my.host.features.mediaReview` (enabled on Kamino, ZaphodBeeblebrox, Pabu);
asserts `my.host.features.smbMedia`. Installs `media-review` (GUI) with a desktop
entry, plus read-only CLI helpers (`media-health plan/status`). The GUI gains:

- an **Approvals** tab (probation): staged imports/re-downloads with the
  evidence (title-card frames, lengths); approve/reject writes a decision file
  the Atlas healer picks up;
- a **Problems** view of the healing queue;
- the existing review queues for downloads and `split-library`, now reading
  paths from the store instead of hard-coded defaults.

`smb-media` change: add `cache=none`-style directory-cache disabling
(`max_cached_dirs=0`; fall back to `actimeo=0` if the kernel lacks it) so
server-created files show up immediately; also fix its description
(`/mnt/videos` → `/mnt/media`).

The Samba `media` share itself is defined in
`modules/hosts/atlasuponraiden/services/_services.nix`; the `force group` /
mask settings below go there.

### Shared store permissions (my call)

The store on the share is written by two identities: `media-health` on Atlas
and `sam` from the laptops over SMB (approvals, review decisions). Both are in
group `media`. To keep every file writable by both: the store directories are
group `media` with the setgid bit (created by `systemd.tmpfiles` on Atlas), the
units run with `UMask=0002`, and the Samba `media` share gets
`force group = media`, `create mask = 0664`, `directory mask = 2775`. Writes
stay atomic (write temp + rename), so a laptop never sees a half-written record.

### One-time migration (documented runbook, not code)

1. Sonarr & Radarr: Settings → Media Management → Permissions: chmod folders
   `775`, files `664`, group `media`.
2. `chgrp -R media` + `chmod -R g+w` over the library roots and the existing
   stores (`downloads/split*/.splitdb`), run once as root.
3. Stop the tmux jobs on Atlas at a quiet point; the store on the share carries
   all progress over; enable the module; deploy.
4. Remove `~/.config/split-tool/*.json` from laptops after deploy.

## Left to the builder

- Package layout inside `_src/` (module boundaries between scan/fix/heal).
- Exact systemd hardening (`ProtectSystem`, `ReadWritePaths` for the media
  roots and the store) as long as the units can read downloads and write library + store.
- Freeze mechanism details (`systemctl freeze` vs `KillSignal`-style cgroup
  signals) as long as it's resumable and fail-safe.
- Test strategy: unit tests for the pure parts (name parsing, title matching,
  VTT→SRT, cut placement), a `nix flake check` package test, and a scratch-store
  integration run on Atlas before enabling `heal`.

## Other *arr tools (my call on phasing)

| Tool | Role | Phase |
|---|---|---|
| Sonarr 4K / Radarr 4K | same healing as their non-4K twins | **1** |
| Profilarr | *prevention*: custom formats that down-rank releases we know cause trouble (DTS/TrueHD-only audio, Hi10P, MP4 container, single-number multi-story packs) so fewer bad files arrive | 2 |
| Bazarr | after a split/remux, ask Bazarr to fetch or re-sync subtitles for the new single episodes that lack them | 2 |
| arr-sync / *arr webhooks | Sonarr/Radarr "On Import" webhook triggers an immediate check of the new file instead of waiting for the nightly pass | 2 |
| Prowlarr, autobrr | no role: searches already go through Sonarr/Radarr, which use Prowlarr | — |

## Phase 2 (not now)

Dashboard (reads the same store), optional automatic imports/re-downloads
after probation, title-card verification for more series, MP4→MKV for the
rest of the library after measuring phase-1 results, and the phase-2 tool
integrations above.
