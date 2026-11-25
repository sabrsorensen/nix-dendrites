# media-health Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the hand-run media scripts into a packaged, self-healing `media-health` service on AtlasUponRaiden plus a `media-review` feature on the workstations.

**Architecture:** One stdlib-only Python package (`media_health`, with a `media_review` Tk GUI) built by `buildPythonApplication` from `modules/services/media-health/_src/`. The Atlas service module runs its subcommands as systemd units/timers under a `media-health` user (group `media`) with sops secrets; the workstation feature installs the GUI. Shared state stays in the existing JSON store on the share.

**Tech Stack:** Nix flake-parts (dendritic, import-tree), sops-nix, Python 3 stdlib + tkinter, ffmpeg (VAAPI via intel-media-driver), mkvtoolnix, tesseract, mpv, pytest.

**Spec:** `docs/superpowers/specs/2026-11-25-media-health-design.md`

**Source being ported:** `~/gen_sync/backup/scripts/{split_batch,split_gui,media_check,media_fix,media_dedupe,add_theme,media_governor}.py` and `~/libcheck/{freezes,cardsheet,sb_cards,compat,endgap}.py` on Atlas. Port behaviour as-is unless a task says otherwise; their docstrings describe intent.

## Global Constraints

- Python: stdlib only (+ tkinter for the GUI); no network calls except to the configured local *arr/Tautulli/Gotify URLs.
- Every file change is build-to-temp → verify → `os.replace` over the target; never write a library/download file in place (hardlinked seeding copies must survive).
- Release grabs: BroadcasTheNet first (`indexerId` from config, `1` today); 1337x never without approval.
- Never import a multi-episode file; packs that pair stories are removed from the *arr queue with `removeFromClient=false&blocklist=false` and split.
- Probation: `probation = true` by default — imports and re-downloads become "awaiting approval"; `autoRedownload = false` by default.
- Units: `Nice=15`, `IOSchedulingClass=idle`, `UMask=0002`, user `media-health`, group `media`, `SupplementaryGroups=render`.
- *arr instances: Sonarr `127.0.0.1:8989`, Sonarr 4K `:8990`, Radarr `:7878`, Radarr 4K `:7879`; paths from `config.my.media.dataRoot`.
- Secrets env keys: `SONARR_API_KEY`, `SONARR4K_API_KEY`, `RADARR_API_KEY`, `RADARR4K_API_KEY`, `TAUTULLI_API_KEY`, `GOTIFY_TOKEN`.
- Store location unchanged: `<dataRoot>/downloads/split/.splitdb` and `<dataRoot>/downloads/split-library/.splitdb`.
- Repo rules: modules gate on `my.host.services.mediaHealth` / `my.host.features.mediaReview`; private payloads in `_*.nix`; `git add -N` new files before evaluating; `flake.nix` is generated.

## Review Focus

- **Tautulli unreachable or governor killed** → jobs are never left frozen: governor thaws on start, on SIGTERM, and treats API errors as "leave as is" (Task 9 test `test_governor_thaws_on_exit_and_start`).
- **Laptop writes an approval over SMB while the healer reads** → a reader never sees a partial record (atomic write; Task 2 test `test_store_put_is_atomic_under_concurrent_read`).
- **File hardlinked to a seeding download** gets fixed/split → the download's inode and bytes are unchanged (Task 5 test `test_fix_preserves_hardlinked_original`).
- **Series lives in the 4K instance** → imports/rescans go to Sonarr 4K / Radarr 4K chosen by root folder, never the wrong instance (Task 3 test `test_instance_for_path_picks_owner_by_root_folder`).
- **Subtitle cue spans a cut / open-GOP source** → theme join and split verification measure video length and fall back to re-encode instead of producing gaps or undecodable joins (Task 7 tests `test_theme_clips_overrunning_subtitles`, `test_theme_reencodes_when_lossless_join_breaks`).

---

## File Structure

```
modules/services/media-health/
  media-health.nix            # public module: options + gate
  _media-health.nix           # units, user, tmpfiles, sops, config.json
  _package.nix                # buildPythonApplication (used by both modules)
  _src/
    pyproject.toml
    media_health/
      __init__.py  cli.py     # `media-health <cmd>` dispatcher
      config.py               # config.json + env secrets
      store.py                # JSON store (atomic), done.json/index.json
      names.py                # filename parsing, title segments, output names
      titles.py               # Sonarr title matching, target episodes
      arr.py                  # Sonarr/Radarr/Tautulli/Gotify clients
      media.py                # ffprobe/ffmpeg/mkvmerge wrappers, durations, keyframes, blackdetect
      split.py                # scan/analyze/propose/apply (from split_batch)
      fix.py                  # lossless fixes (from media_fix) + mp4 remux + hi10p
      check.py                # health + compat + end-gap (one pass)
      cards.py  theme.py      # title cards (freeze+OCR), theme prepend
      dedupe.py
      problems.py  heal.py    # problem records, priority queue, probation gating
      monitor.py  governor.py  notify.py
    media_review/
      __init__.py  app.py     # Tk GUI (from split_gui) + Approvals/Problems tabs
      approvals.py            # pure logic behind the Approvals tab
    tests/ ...                # one test file per module above
modules/features/media-review/
  media-review.nix  _media-review.nix
docs/media-health-runbook.md
```

Modified: `modules/hosts/atlasuponraiden/services/_services.nix` (Samba share), `modules/hosts/atlasuponraiden/host/_host.nix` (enable), `modules/hosts/{kamino,pabu,zaphodbeeblebrox}/host/_host.nix` (enable), `modules/features/smb-media/smb-media.nix`; in nix-secrets: `env_files/media-health.env`, `.sops.yaml`.

Tests run with `cd modules/services/media-health/_src && nix shell nixpkgs#python3Packages.pytest nixpkgs#ffmpeg nixpkgs#mkvtoolnix-cli nixpkgs#tesseract -c pytest -q tests/<file>` and again in the package build (`pytestCheckHook`). Media tests generate tiny synthetic videos with ffmpeg `lavfi` (`testsrc`, `sine`, `drawbox` blacks) in `tmp_path`, as in the session's prototypes.

---

### Task 1: Package skeleton, names and titles

**Files:**
- Create: `_src/pyproject.toml`, `_src/media_health/{__init__,cli,names,titles}.py`, `_package.nix`, `_src/tests/{test_names,test_titles}.py`

**Interfaces:**
- Produces: `names.parse_name(filename:str)->dict|None` (keys `prefix, sep, season, eps, tail`), `names.title_segments(filename)->list[str]`, `names.output_names(rel:str, season:int, episodes:list[int|list[int]])->list[str]`, `titles.match_titles(filename, eps:list[dict], season:int|None)->list[tuple]`, `titles.title_check(filename, eps)->dict`, `titles.strong_titles(check)->list|None`, `titles.target_episodes(rel, info)->tuple[int,list[int]]|None` (ascending), `cli.main(argv)`.

- [ ] **Step 1: Write failing tests** (`test_names.py`, `test_titles.py`), assertions taken from the session's real cases:
```python
p = parse_name("PAW.Patrol.S11E26-E27.Pups.vs.The.Robo-Ducky.-.Pups.Save.the.Lost.Penguin.1080p.PMTP.WEB-DL.DDP5.1.H.264-Dooky.mkv")
assert (p["season"], p["eps"]) == (11, [26, 27])
assert parse_name("Daniel.Tigers.Neighborhood.S06E30-31.X.1080p.PBSK.WEB-DL.AAC.2.0.H.264-4f8c.mkv")["eps"] == [30, 31]
assert parse_name("Hello Kitty Super Style! - 10x02 - Plushie Life.mkv")["eps"] == [2]
assert parse_name("Hello Kitty Super Style!.S11.E03.Three`s a Crowd.1080p.WEB.AAC-2.H264-NOGRP.mp4")["season"] == 11
assert title_segments("CatDog.S01E14E15.Fistful.of.Mail.&.Armed.and.Dangerous.576p.AMZN.WEB-DL.DDP2.0.H.264 BTN.mkv") == ["Fistful of Mail", "Armed and Dangerous"]
assert output_names("x/CatDog.S02E15E16E17.The.Unnatural.&.Skiing.&.Dog.Ate.It.576p.AMZN.WEB-DL.DDP2.0.H.264 BTN.mkv", 2, [15]) == ["CatDog.S02E15.576p.AMZN.WEB-DL.DDP2.0.H.264 BTN.mkv"]  # 'It' is not a release tag
assert output_names("x/SpongeBob.SquarePants.S04E19.1080p.AMZN.WEB-DL.DD2.0.H264-BTN.mkv", 4, [[4, 32], [5, 10]]) == ["SpongeBob.SquarePants.S04E32.1080p.AMZN.WEB-DL.DD2.0.H264-BTN.mkv", "SpongeBob.SquarePants.S05E10.1080p.AMZN.WEB-DL.DD2.0.H264-BTN.mkv"]
# titles: out-of-order segments still yield ascending targets; 'Tresspassing' typo is unmatched, not mismatched
```
- [ ] **Step 2: Run, expect import failures.**
- [ ] **Step 3: Port** `parse_name`, `title_segments`, `output_names` (with `[season, ep]` support, no `it` in `QUALITY_RE`), `match_titles`, `title_check`, `strong_titles`, `target_episodes` (sorted) from `split_batch.py`; `cli.main` dispatches subcommands registered by later tasks.
- [ ] **Step 4: `_package.nix`**: `buildPythonApplication { pname = "media-health"; src = ./_src; pyproject = true; build-system = [ setuptools ]; dependencies = [ tkinter ]; nativeCheckInputs = [ pytestCheckHook ffmpeg mkvtoolnix-cli tesseract ]; makeWrapperArgs = PATH prefix ffmpeg mkvtoolnix-cli tesseract mpv + `LIBVA_DRIVERS_PATH=${intel-media-driver}/lib/dri` + `LIBVA_DRIVER_NAME=iHD`; }`; console scripts `media-health = media_health.cli:main`, `media-review = media_review.app:main`.
- [ ] **Step 5: Run tests and `nix build --impure --expr '(import <nixpkgs> {}).callPackage ./modules/services/media-health/_package.nix {}'`** — tests pass inside the build.
- [ ] **Step 6: Commit** `feat(media-health): package skeleton, name parsing and title matching`

### Task 2: Config and store

**Files:** Create `media_health/{config,store}.py`, `tests/{test_config,test_store}.py`

**Interfaces:**
- Produces: `config.load(path="/etc/media-health/config.json", env=os.environ)->Config` (dataclass: `data_root, stores:dict[str,str] ("downloads","library"), roots:dict[str,str], instances:list[Instance(name,kind,url,key,root_folders)], tautulli_url, tautulli_key, gotify_url, gotify_token, probation:bool, auto_redownload:bool, btn_indexer_id:int, jobs:int, governor_idle_minutes:float, theme_series:list[dict]`); `store.Store(out_dir)` with `get/put/delete/all(kind)`, `index()/write_index()`, `done_index()/write_done_index()`, `sonarr()/write_sonarr()`, `series(inst,id)/write_series()`; kinds now include `problems`, `approvals`.

- [ ] **Step 1: Failing tests**: config merges JSON + env secrets (`SONARR_API_KEY` etc.) and rejects a missing key with `ConfigError` naming it; `test_store_put_is_atomic_under_concurrent_read` (a reader thread looping `get()` during 500 `put()`s never sees invalid JSON); new files created by `put` have mode `0o664` under umask `0o002`.
- [ ] **Step 2: Run, expect failures.**
- [ ] **Step 3: Implement** (port `Store` from `split_batch.py`; temp file in the same directory + `os.replace`; `done_index` merges `done.json` with the directory listing).
- [ ] **Step 4: Tests pass.** **Step 5: Commit** `feat(media-health): config and atomic JSON store`

### Task 3: *arr / Tautulli / Gotify clients

**Files:** Create `media_health/arr.py`, `tests/test_arr.py` (fake server: `http.server` on `127.0.0.1:0` returning fixture JSON).

**Interfaces:**
- Produces: `arr.Sonarr(instance)`: `parse(title)`, `series()`, `episodes(series_id)->list[dict]` (with `runtime`, `file_eps`, `file`, `scene`), `queue(series_id)`, `remove_from_queue(qid)` (always `removeFromClient=false&blocklist=false`), `releases(series_id, season)`, `grab(release)` (refuses non-preferred indexer unless `allow_fallback=True`), `manual_import(files:list[dict], import_mode="move")`, `rescan(series_id)`; `arr.Radarr(instance).rescan_movie(movie_id)`, `movie_for_path(path)`; `arr.instance_for_path(path, instances)->Instance`; `arr.Tautulli(url,key).activity()`, `.history(**filters)`, `.metadata(rating_key)`, `.plex_log(window)`; `arr.Gotify(url,token).send(title, message, priority)`.

- [ ] **Step 1: Failing tests**: `test_instance_for_path_picks_owner_by_root_folder` (`/x/4k_shows/Show/S1/a.mkv` → Sonarr 4K); `test_grab_refuses_non_btn_without_fallback`; `test_remove_from_queue_keeps_client_download` (asserts query string); `test_manual_import_payload` (series/episode IDs, `importMode`); Tautulli history paging.
- [ ] **Step 2–4:** run (fail) → implement (urllib, `X-Api-Key`; Tautulli `apikey` query; Gotify `X-Gotify-Key`) → pass.
- [ ] **Step 5: Commit** `feat(media-health): *arr, Tautulli and Gotify clients`

### Task 4: Media primitives and splitting

**Files:** Create `media_health/{media,split}.py`, `tests/{test_media,test_split}.py`

**Interfaces:**
- Consumes: Tasks 1–3.
- Produces: `media.probe_duration(path)`, `media.video_duration(path)`, `media.keyframes(path)`, `media.black_detect(path, gpu=False)`, `media.place_cut(black, kfs)->{"t","method"}`, `media.snap_method(t,kfs)`; `split.scan(cfg, store_name, only=None, list_file=None, jobs=None)`, `split.episodes(cfg, store_name, refresh=False)`, `split.analyze(index, meta)->dict` (statuses `single|rename|in-library|auto|review`, using per-episode Sonarr runtimes and title-confirmed series reference lengths), `split.split_file(cfg, store, rel, decision)` (copy-mode via mkvmerge, retry as exact on length mismatch, verify by **video** length), `split.apply(cfg, store_name, auto=False, watch=False)`; CLI `scan|episodes|plan|apply`.

- [ ] **Step 1: Failing tests** on synthetic files: 2-episode file with keyframe inside the black → lossless, parts 200.0 s ±0.1; mislabelled double → `review` with reason; Abby-style double-length special whose Sonarr runtime matches → `single`; `test_split_verifies_video_length_not_container` (subtitle cue running 3 s past the cut does not fail verification); `test_apply_reads_done_from_local_listing_on_server` (stale `done.json` with an error record doesn't block a retry).
- [ ] **Step 2–4:** run → port from `split_batch.py` (no `/nix/store` glob for VAAPI: use `LIBVA_*` env from the wrapper; GPU slots only if `vainfo`-style init succeeds) → pass.
- [ ] **Step 5: Commit** `feat(media-health): scanning, analysis and verified splitting`

### Task 5: Lossless fixes, dedupe

**Files:** Create `media_health/{fix,dedupe}.py`, `tests/{test_fix,test_dedupe}.py`

**Interfaces:**
- Produces: `fix.plan_file(path)->dict` (actions incl. new `remux_mp4`, `hi10p`), `fix.apply(cfg, paths, jobs=3)->list[dict]`, `fix.undo(path)`; `dedupe.candidates(cfg, skip:set)`, `dedupe.apply(cfg, limit=0)`.
- Behaviour to port from `media_fix.py`/`media_dedupe.py`, plus: `remux_mp4` → mkvmerge to `.mkv`, then (later, Task 8) *arr rescan; `hi10p` → `hevc_vaapi` 10-bit (`-qp 22`) falling back to `libx265 -crf 20` when VAAPI is unavailable; VTT → SRT via the built-in converter.

- [ ] **Step 1: Failing tests:** WebVTT with `STYLE` block and no blank line after the header converts with equal cue counts; DTS default (`-c:a dca -strict -2`) gains AC3 default, DTS kept; existing AC3 gets promoted instead; `test_fix_preserves_hardlinked_original` (second link's inode/bytes unchanged); `undo` restores the original WebVTT; MP4 with `mov_text` + data track remuxes to MKV with SRT and equal video duration; dedupe links only byte-identical pairs.
- [ ] **Step 2–4:** run → implement → pass. **Step 5: Commit** `feat(media-health): lossless fixes, MP4 remux, Hi10P, dedupe`

### Task 6: Library health check

**Files:** Create `media_health/check.py`, `tests/test_check.py`

**Interfaces:** Produces `check.check_file(path)->{"problems":[...], "issues":[...], "end_gap":float|None}` and `check.run(cfg, roots, results_path, jobs)` (incremental by size+mtime); problem/issue strings keep today's prefixes (`unreadable subtitle track`, `no audio track`, `end of file won't decode`, `no video in the last 3s`, `can't be opened`, `dolby vision profile …`, `image subtitles … forces a video transcode`, `old video codec`, `10-bit H.264`).

- [ ] **Step 1: Failing tests:** truncated file → `no video in the last 3s`; WebVTT → `unreadable subtitle track`; video-only → `no audio track`; MP4 → reported container `mp4`; end_gap measured from packets.
- [ ] **Step 2–4:** run → merge `media_check.py`, `compat.py`, `endgap.py` → pass. **Step 5: Commit** `feat(media-health): one-pass health and compatibility check`

### Task 7: Title cards and theme

**Files:** Create `media_health/{cards,theme}.py`, `tests/{test_cards,test_theme}.py`

**Interfaces:** Produces `cards.freezes(path, start=0, length=None)->list[(t,dur)]`, `cards.candidates(rec, freezes)->list[t]` (still ≤3 s after a black end), `cards.ocr(image)->str`, `cards.contact_sheet(rows, out_png)`; `theme.theme_end(rec)->float|None`, `theme.clip_subtitles(theme_mkv, work)->path`, `theme.add(src, part, t_end, reencoded, work)`, `theme.run(cfg, store_name, series_cfg, skip:set)`; per-series config `{"pattern": regex, "theme_end": [38, 75], "skip": ["S05E02","S05E26"]}`.

Also produces `cards.verify_part(part_path, expected_title:str, series_titles:list[str])->{"verdict":"match|mismatch|unreadable","read":str,"best":str|None}` — reads the title card in the part's first 90 s (after the theme, if one was added) by OCR and fuzzy-matches it against the series' Sonarr titles.

- [ ] **Step 1: Failing tests:** `test_verify_part_flags_wrong_episode` (part whose card reads "Shutter Monkey" checked against expected "The Great Monkey Detective" → `mismatch`, `best` = "Shutter Monkey"); `test_theme_clips_overrunning_subtitles` (cue ending 1.3 s after the theme cut → joined length = theme + part ±0.6 s); `test_theme_reencodes_when_lossless_join_breaks` (open-GOP part: lossless join fails the decode check, fallback re-encodes and passes); `test_theme_skips_listed_episodes`; freeze candidate after a 1 s black is found.
- [ ] **Step 2–4:** run → port `freezes.py`/`cardsheet.py`/`sb_cards.py`/`add_theme.py` → pass. **Step 5: Commit** `feat(media-health): title-card detection and theme prepend`

### Task 8: Problems, healing queue, probation

**Files:** Create `media_health/{problems,heal}.py`, `tests/{test_problems,test_heal}.py`

**Interfaces:**
- Consumes: Tasks 2–7.
- Produces: `problems.Problem` (dataclass `file, cls, evidence:dict, priority:int, state:"new|fixing|fixed|awaiting_approval|approved|rejected|failed|flagged", updated:int`); `problems.record(store, problem)` (dedup by `file+cls`); `heal.priority(problem, recent_failures:set, watched_series:set)->int` (playback failure in last 7 days > watched series > rest, then age); `heal.run_once(cfg, max_items)`; class→action table exactly as the spec's healing table; probation turns `import`/`redownload` actions into `awaiting_approval` and reads `approvals/<key>.json` (`{"decision":"approve|reject","by","at"}`).
- [ ] **Step 1: Failing tests:** ordering (failed-playback file first); `test_probation_blocks_import_until_approved`; `test_split_part_staged_only_when_title_card_matches` (a `mismatch` or `unreadable` verdict from `cards.verify_part` sends the part to review instead of staging it for import — this caught two mislabelled library files in the 2026-11-25 pilot); `test_import_verified_after_manual_import` (fake Sonarr: after the import command, every target episode reports the new file and the old multi-episode file id is gone — otherwise the problem goes to `failed` and Gotify is called); `test_auto_redownload_false_never_grabs`; paired-pack class removes from queue keeping client and enqueues split; unknown-cause playback problem → `flagged` + one Gotify call; MP4 remux triggers rescan on the instance from `instance_for_path`.
- [ ] **Step 2–4:** run → implement → pass. **Step 5: Commit** `feat(media-health): problem records and probation-gated healing queue`

### Task 9: Monitor, governor, notifications

**Files:** Create `media_health/{monitor,governor,notify}.py`, `tests/{test_monitor,test_governor,test_notify}.py`

**Interfaces:**
- Produces: `monitor.stuck_seconds(play, length)->float`, `monitor.run_once(cfg)` (Tautulli history since last run + Plex log error lines → `Problem`s; hang = `stuck > 60` on direct-play to Samsung, early stop during audio transcode of DTS/TrueHD); `governor.run(cfg, units:list[str], interval=30, idle_minutes=5, systemctl="systemctl")` using `systemctl freeze/thaw <unit>`; `notify.digest(cfg, since)`.
- [ ] **Step 1: Failing tests:** stuck metric on the SpongeBob history fixture (S2E28 → +193 s flagged; S3E34 → +1 s not); `test_governor_thaws_on_exit_and_start` (fake `systemctl` script logging calls; SIGTERM → `thaw` for every unit); Tautulli error → no freeze/thaw call; digest groups by class.
- [ ] **Step 2–4:** run → implement → pass. **Step 5: Commit** `feat(media-health): playback monitor, stream governor, Gotify digest`

### Task 10: Review GUI with Approvals and Problems

**Files:** Create `media_review/{__init__,app,approvals}.py`, `tests/test_approvals.py`

**Interfaces:** Consumes `store`, `problems`. Produces `approvals.pending(store)->list[dict]`, `approvals.decide(store, key, decision, by)`; `app.main(argv)` — the ported `split_gui.py` (whole-file slider, Ctrl decisions, similar-cut button, ascending episode suggestions) taking store paths from `/etc/media-health/config.json` or `--root/--out`, plus tabs **Approvals** (evidence: frames, lengths, expected titles) and **Problems** (queue view, read-only).
- [ ] **Step 1: Failing tests** for `approvals` (decide writes atomically; pending excludes decided).
- [ ] **Step 2–4:** run → implement → pass; GUI smoke under `xvfb-run` against a **scratch copy** of a store (never the live share): open, switch tabs, approve one item, assert the decision file appears in the scratch store.
- [ ] **Step 5: Commit** `feat(media-review): review GUI with approvals and problems tabs`

### Task 11: Atlas service module, secrets, Samba

**Files:**
- Create: `modules/services/media-health/{media-health,_media-health}.nix`
- Modify: `modules/hosts/atlasuponraiden/host/_host.nix` (`services.mediaHealth = true`), `modules/hosts/atlasuponraiden/services/_services.nix` (media share: `"force group" = "media"; "create mask" = "0664"; "directory mask" = "2775";`)
- nix-secrets: `env_files/media-health.env` (via `sops`), `.sops.yaml` rule `path_regex: env_files/media-health.env` → AtlasUponRaiden + Kamino + ZaphodBeeblebrox keys

**Interfaces:** Options `my.host.services.mediaHealth` (enable), `my.mediaHealth.{probation=true, autoRedownload=false, jobs=24, gpuJobs=4, governorIdleMinutes=5, btnIndexerId=1, themeSeries=[SpongeBob entry], gotifyUrl (default local listener, as unit-failure-alerts)}`. Writes `/etc/media-health/config.json`. Units: `media-health-governor` (service), `media-health-splitter` (service, downloads + library stores), `media-health-scan`/`-check` (02:00 timers), `media-health-monitor` (15 min), `media-health-heal` (10 min); tmpfiles: store dirs `2775 media-health media`.

- [ ] **Step 1:** API keys: ask the user to run `sops env_files/media-health.env` in nix-secrets and paste the six values (Sonarr/Tautulli/Gotify values are in `~/.config/split-tool/*.json`; Sonarr 4K, Radarr, Radarr 4K come from each app's Settings → General). Add the `.sops.yaml` rule first. Bump the `nix-secrets` input.
- [ ] **Step 2:** Write the two module files; `git add -N`; `just write-flake` if any input changed.
- [ ] **Step 3: Verify evaluation:** `nix eval .#nixosConfigurations.AtlasUponRaiden.config.system.build.toplevel.drvPath` succeeds; `nix eval .#nixosConfigurations.AtlasUponRaiden.config.systemd.services.media-health-heal.serviceConfig.User` → `"media-health"`; same eval for Kamino shows no `media-health` units (gate works).
- [ ] **Step 4: Commit** `feat(media-health): Atlas service module, secrets and Samba share masks` (nix-secrets commit separately).

### Task 12: Workstation feature and smb-media

**Files:** Create `modules/features/media-review/{media-review,_media-review.nix}`; modify `modules/features/smb-media/smb-media.nix` (description → `/mnt/media`; mount options add `max_cached_dirs=0`), `modules/hosts/{kamino,pabu,zaphodbeeblebrox}/host/_host.nix` (`features.mediaReview = true`).

**Interfaces:** `my.host.features.mediaReview` — asserts `features.smbMedia`; installs the package from `../../services/media-health/_package.nix` and a `.desktop` entry for `media-review`; writes `/etc/media-health/config.json` with laptop paths (`/mnt/media`) and no secrets.

- [ ] **Step 1:** Write modules; `git add -N`.
- [ ] **Step 2: Verify:** Kamino toplevel drvPath evaluates; `nix eval .#nixosConfigurations.Kamino.config.fileSystems."/mnt/media".options` contains `max_cached_dirs=0`; a host without `smbMedia` but with `mediaReview` fails the assertion (`nix eval` on a throwaway override).
- [ ] **Step 3: Commit** `feat(media-review): workstation review feature; smb-media dir caching off`

### Task 13: Runbook and cutover

**Files:** Create `docs/media-health-runbook.md`; modify `README.md`/`CLAUDE.md` related-docs list.

- [ ] **Step 1:** Write the runbook from the spec's migration section, plus: stop tmux windows `scan apply libapply fix dedupe theme` on Atlas only after their current file finishes; `chgrp -R media` + `chmod -R g+w` (library roots + both stores); Sonarr/Sonarr 4K/Radarr/Radarr 4K permission settings; deploy; check `systemctl status media-health-*`; `journalctl -u media-health-governor` shows "thawed" at start; remove `~/.config/split-tool/*.json` from laptops.
- [ ] **Step 2: Dry run with the user** (they run the root steps); confirm `media-health plan` on Atlas reports the same counts as the last tmux `plan`.
- [ ] **Step 3: Commit** `docs(media-health): runbook`
