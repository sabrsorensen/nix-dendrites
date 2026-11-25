# media-health runbook

How to switch AtlasUponRaiden from the hand-run scripts (tmux session `split`,
`~/gen_sync/backup/scripts`) to the `media-health` services, how to check them,
and how to back out. Design: [superpowers/specs/2026-11-25-media-health-design.md](superpowers/specs/2026-11-25-media-health-design.md).

## What runs where

| Unit (Atlas) | When | Does |
|---|---|---|
| `media-health-governor` | always | freezes the job units below while anyone streams from Plex; thaws 5 min after the last stream, and on start/stop |
| `media-health-splitter` | always | splits approved + confident multi-episode **downloads** into `downloads/split` |
| `media-health-splitter-library` | always | splits **approved** library files into `downloads/split-library` (`my.mediaHealth.librarySplitAuto` adds confident ones) |
| `media-health-scan` | 02:00 | scans new downloads, looks them up in Sonarr, adds the SpongeBob theme to new splits; also lists the library files Sonarr has as multi-episode and scans them for review |
| `media-health-check` | 03:30 | health + Samsung-compatibility check of new/changed library files |
| `media-health-monitor` | every 15 min | Tautulli history + Plex log → playback problems |
| `media-health-heal` | every 10 min | works the problem queue: fixes, title-card-verified imports, BTN re-downloads (approval-gated in probation) |
| `media-health-digest` | 08:00 | Gotify summary |

Workstations (`my.host.features.mediaReview`): `media-review` GUI (Splits / Approvals / Problems), reading the stores over `/mnt/media`.

State: stores at `/AnomalyRealm/media/downloads/split{,-library}/.splitdb` (problems + approvals live in `split-library`), fix staging and the 14-day trash of remuxed/re-encoded originals at `/AnomalyRealm/media/.media-health/stage`, logs/undo records/check results in `/var/lib/media-health`.

## Cutover

### 1. Secrets (Kamino)

`.sops.yaml` in nix-secrets already covers `env_files/media-health.env` (same rule as arr-sync). Create it:

```sh
cd ~/src/nix-secrets
sops env_files/media-health.env
```

with

```
SONARR_API_KEY=...       # ~/.config/split-tool/sonarr.json, instance "sonarr"
SONARR4K_API_KEY=...     # same file, instance "sonarr4k"
RADARR_API_KEY=...       # Radarr → Settings → General → API Key
RADARR4K_API_KEY=...     # Radarr 4K → Settings → General → API Key
TAUTULLI_API_KEY=...     # ~/.config/split-tool/tautulli.json
GOTIFY_TOKEN=...         # ~/.config/split-tool/gotify.json (an application token)
```

Commit nix-secrets (the `.sops.yaml` change and the new file), push, then in nix-dendrites `nix flake update nix-secrets`.
`nix eval --raw .#nixosConfigurations.atlasuponraiden.config.system.build.toplevel.drvPath` must now succeed.

### 2. Permissions (Atlas, as root, once)

Sonarr, Sonarr 4K, Radarr, Radarr 4K → Settings → Media Management → Permissions: **Set Permissions** on,
chmod folder `775`, chown group `media`.

The library folders are already `sam:media 775`; the files inside and the stores are not all group-writable:

```sh
cd /AnomalyRealm/media
chgrp -R media tv_shows 4k_shows anime movies 4k_movies downloads/split downloads/split-library
chmod -R g+w   tv_shows 4k_shows anime movies 4k_movies downloads/split downloads/split-library
find downloads/split downloads/split-library -type d -exec chmod g+s {} +
```

(`sam` is already in `media`; Samba now forces group `media` with masks 664/2775 for files written from the laptops.)

### 3. Stop the tmux jobs (Atlas)

At a quiet point, in tmux session `split`, let each of these finish its **current** file, then Ctrl+C:
`scan`, `scan2`, `apply`, `libscan`, `libapply`, `fix`, `dedupe`, `theme`.
Everything they did is in the stores, so the services pick up where they left off.
(`fix` had stopped at 129/1068 on 2026-11-25; the healer re-finds the rest from the nightly check.)

### 4. Deploy

When nobody is watching (Plex restarts, and this deploy also carries Plex's switch to host networking):

```sh
nixos-rebuild switch --flake ~/src/nix-dendrites#atlasuponraiden --target-host AtlasUponRaiden --sudo
```

then the laptops (`#kamino`, `#pabu`, `#zaphodbeeblebrox`) — they get `media-review` and the uncached `/mnt/media` mount.

**Tautulli** (because of Plex host networking): Settings → Plex Media Server → address `10.88.0.1`, port `32400`.
Remote access check: your Plex URL in a private window must still ask you to sign in.

### 5. Check

```sh
systemctl list-units 'media-health-*'                 # governor + both splitters running
systemctl list-timers 'media-health-*'                # five timers
journalctl -u media-health-governor -n 5              # "governor started; thawed ..."
sudo -u media-health media-health plan --store downloads
```

`plan` should match the last tmux `plan` (2026-11-25: 3,212 scanned — 2,240 single, 431 review, 431 done,
109 in library, 1 approved; the live scan was still adding files).

First heal run, watched:

```sh
systemctl start media-health-heal && journalctl -u media-health-heal -f
```

Open **media-review → Problems** on a laptop: fixes should show `fixed`, imports `awaiting_approval`
(probation), anything odd `flagged`. Approvals appear in **media-review → Approvals** and as a Gotify message.

### 6. Retire the old setup

On the laptops: `rm ~/.config/split-tool/*.json` (the keys now live only in sops).
The scripts in `~/gen_sync/backup/scripts` and `~/libcheck` on Atlas are no longer used.

## Running commands by hand

Commands that only read or write files (`plan`, `scan`, `check`, `fix`, `fix undo`, `dedupe`, `theme`) work as the
service user without secrets: `sudo -u media-health media-health ...`. Commands that call Sonarr/Radarr/Tautulli
(`episodes`, `library-list`, `heal`, `monitor`, `digest`) need the sops environment - start the unit
(`systemctl start media-health-heal`) or use

```sh
systemd-run --pty --wait -p User=media-health -p Group=media -p UMask=0002 \
  -p EnvironmentFile=/run/secrets/media-health_env media-health episodes --store library --list FILE
```

## Frozen units

While someone streams, the governor freezes the job units, and systemd refuses to stop or restart a frozen unit.
Deploys that change the package restart the governor first (it thaws everything as it exits). For anything else -
deploying a config-only change mid-stream, or stopping a job by hand - stop the governor first:
`systemctl stop media-health-governor` (thaws), do the work, `systemctl start media-health-governor`.

## Day to day

- **Approve imports / re-downloads**: media-review → Approvals → *Show title cards* → Approve / Reject.
- **Review uncertain splits**: media-review → Splits (as before; the splitter service picks decisions up).
- **Split library files**: the nightly scan queues every multi-episode file Sonarr knows about; review them with
  `media-review --store library` (Splits tab). Approved ones are split by `media-health-splitter-library`, then
  imported through Approvals.
- **Title card couldn't be read**: the import shows up in Approvals - *Show title cards*, check the frames, approve or reject.
- **Title card shows a different episode**: the problem is `flagged` (Problems tab); re-review that file's split in Splits.
- **Undo a fix**: `sudo -u media-health media-health fix undo /AnomalyRealm/media/...` (lossless fixes are rebuilt;
  remuxes/re-encodes restore the original from the trash for 14 days).
- **Hardlink de-duplication** (manual): `sudo -u media-health media-health dedupe --plan`, then without `--plan`.
- **Leave probation** once the approvals have looked right for a while: `my.mediaHealth.probation = false;`
  (re-downloads still need approval unless `my.mediaHealth.autoRedownload = true;`).

## Backing out

```sh
systemctl stop media-health-governor      # thaws everything first - frozen units can't be stopped
systemctl stop 'media-health-*'
```

Set `my.host.services.mediaHealth = false;` and deploy. The stores are unchanged and still work with the old scripts.
Every fix has an undo record in `/var/lib/media-health/undo`.
