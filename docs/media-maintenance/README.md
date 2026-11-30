# Media maintenance playbook (Atlas)

Hands-on procedures, decision rules and tools that came out of the Nov 2026 library cleanup
(splitting joined episodes, relabelling, gap-filling, torrent and backup cleanup). The services themselves
are in [../media-health-runbook.md](../media-health-runbook.md); this is the manual toolbox around them.
Tools live in [`tools/`](tools/); copy them to Atlas (`scp -r tools AtlasUponRaiden:/tmp/mh-tools`).

## Ground rules

- **Never trust a filename or a Sonarr slot.** Releases are mislabelled (a "S05E42E43" that is E49+E50),
  library files sit in the wrong slot (CatDog S04E01–E03 held a special), and "single" files hold two
  stories. Confirm content with title cards (or subtitles) before any split, import or deletion.
- **No multi-episode files** may remain in the library — Plex plays them wrong. Split, never import paired.
- **Deletions need the user's explicit OK**, by explicit path or torrent hash, after verification.
  Library/downloads/backups alike. Prefer moving to deleting when content exists nowhere else.
- **Seeding:** BTN (landof.tv) packs ≥ 7 days, singles ≥ 24 h; keep privatehd.to seeds. Unregistered
  torrents (tracker says "Unregistered torrent") have no obligation. 1337x only with the user's approval.
- **Secrets:** API keys only in sops (`/run/secrets/media-health_env`). Anything that talks to
  Sonarr/Radarr runs as `media-health` via the user's sudo:
  `ssh -t AtlasUponRaiden 'sudo systemd-run -q --wait --pipe -p User=media-health -p Group=media -p UMask=0002 -p EnvironmentFile=/run/secrets/media-health_env /tmp/mh-NAME [args]'`.
  Store-only scripts (decisions, staging) run as `sam` (group `media`). Approvals in `.splitdb/approvals`
  are the user's sign-off — let the user write them (or run the import script themselves).
- Ignore `crypt/` and `downloads/completed/other`; don't `find` across all of `downloads/completed`.
- Plex streaming freezes the splitters (governor); splits resume 5 min after playback stops.

## Tools

| Tool | What it answers |
|---|---|
| `mh-wrap.sh SCRIPT.py` | builds `/tmp/mh-NAME` that runs a script with the deployed `media_health` package + the unit's PATH |
| `framesheet.sh OUT VIDEO A B STEP` | timestamped contact sheet — read title cards, confirm cuts |
| `cutfind.sh VIDEO` | chapters, black screens and scene changes in the middle of a joined file |
| `cardocr.py` | Tesseract search for the expected title in the first minutes |
| `cardmatch.py` | logo/title-card template match across many episodes (cosine on 32×18 gray) |
| `subsmatrix.py PLAN` | story keywords × files from subtitles, for shows without readable cards |
| `libdecide.py PLAN [--redo] [--apply]` | writes approved split decisions to a store (keyframe-snapped cuts) |
| `joinparts.sh OUT P1 P2…` | lossless join of multi-part specials + duration/chapter/decode checks |
| `splitimport.py PLAN [--apply]` | Sonarr ManualImport of split outputs/extra files into explicit slots |
| `torrent_coverage.py INFO` | per torrent: are its episodes in the library as matching singles? |
| `trash_health.py` | is each media-health trash original's library replacement healthy? |
| `dedupe_against.py DIR REF…` | backup folder vs reference: identical / same audio (FLAC MD5) / unique |
| `fclones_summary.py REPORT` | where duplicate bytes live (which backup is nested in which) |
| `tree_vs_tree.py OLD LIVE` | is an old copy/tarball contained in the live tree (by path, then content) |
| `sonarr-cf/*.json` | Sonarr custom formats for Samsung-2021-safe 4K picks (see below) |

## Recipes

### Split a joined library file (two stories in one slot)
1. Identify both stories: `cutfind.sh` → candidate blacks/scenes/chapters; `framesheet.sh` across the
   middle (e.g. `520 760 6 8 240`) to find story 2's **title card**; read story 1's card at the start.
   Map both titles to Sonarr episode numbers (`get_media_details … detail full`, jq on the saved file).
2. Cut = the black/scene change **immediately before story 2's card**. Not "the longest black near the
   middle" — that has landed inside a story (42–43 %). Confirm with a 2-frame check at cut ±0.3 s.
3. Check every target slot's current content (it will be replaced!) — a slot can hold yet another story.
4. `libdecide.py` plan → dry run → `--apply`. Watch `journalctl -u media-health-splitter-library`.
5. Import: either the user approves heal's `import_split:<abs library path>` record (heal re-verifies cards,
   imports in move mode), or the user runs `splitimport.py` (copy/hardlink mode). Re-check afterwards:
   `ls Season XX | grep -E 'E[0-9]+(-?E[0-9]+|-[0-9]+)'` must be empty (Sonarr also names them `E10-11`).

### Gap-fill / relabel from a download pack
Same as above with `--store downloads` (decisions keyed by the path under `downloads/completed/sonarr`).
Outputs land in `downloads/split/<pack>/`; import with `splitimport.py` `files`. The pack keeps seeding.

### Multi-part special → one specials slot
`joinparts.sh` (same codec/res/fps/audio required; checks duration = sum, chapters, decode across joins),
put the output in a **group-writable** dir under `downloads/split-library/…`, import with `splitimport.py`.

### Which torrents can go?
1. User: `sudo podman exec deluge deluge-console -c /config "info -v" > /tmp/deluge-info.txt`
   (tracker status is only visible there; the Arr MCP queue shows seed time, category, private).
2. `torrent_coverage.py /tmp/deluge-info.txt --status Unregistered --tracker landof` (or `--status "Announce OK"`
   with seed-time rules). `OK` rows: every episode is a library single with matching total length.
3. `CHECK` rows: JOINED → split the library file first; MISSING → import from the torrent; length mismatch →
   mislabelled release or double episode, look at cards. Remove via the Arr MCP `remove_queue_item` (preview →
   confirm token) only after the user's OK; keep a list of removed hashes.
   Deluge's "seeding" time resets on restart/recheck — unregistered status, not seed time, is decisive for dead torrents.

### Empty media-health's trash early
`trash_health.py` (read-only, ~6 parallel decodes, resumable). PASS → original deletable with the user's OK.
Superseded slots are detected by **file owner** (media-health uid = remux output), not mtime. Orphans (no undo
record) are usually shows removed from the library. Iron Chef–style later re-imports show up as DURATION:
superseded, judge by hand.

### Backup dedupe
1. `fclones group --min 1M <dirs> > report` (slow; run in background), then `fclones_summary.py`.
2. For a folder vs the library: `dedupe_against.py FOLDER /AnomalyRealm/media/music --fclones report`.
   identical + same-audio are safe; name-match is often a worse copy (MP3 vs FLAC) — review; unique → ask.
3. Old copies of synced folders: `tree_vs_tree.py OLD LIVE --content-roots <other synced dirs, LIVE/.stversions>`.
   Check which side is a **live Syncthing folder** (`.stfolder`, `~/.config/syncthing/config.xml` paths):
   deleting there propagates to all devices. Files surviving only in `.stversions` will expire.
4. Root-owned trees (`backup/opt`): give the user the exact `sudo rm -rf` line.

### 4K picks for a Samsung 2021 TV (Sonarr custom formats)
TV: HDR10 / HDR10+ / DD+ Atmos OK; **no Dolby Vision** (DV profile 5 without HDR10 fallback = purple/green),
no DTS. DV profile 8.1 with an HDR10 base layer plays as HDR10. Import `tools/sonarr-cf/*.json`
(Settings → Custom Formats → Import) and score in the 2160p profile: DV w/o HDR fallback −10000, HDR10+ +1600,
DV/HDR10 hybrid +1500, HDR10 +1400, DTS −500 (skip if a receiver decodes DTS); minimum CF score 0,
upgrade-until 1600. Regexes match release names only. Sonarr rejects a season pack if any episode already
meets cutoff → grab manually (`get_releases` + `grab_release`, BTN indexer first).

## Identification techniques (when cards are hard)
- **Frame sheets** beat OCR for stylised cards (Hot Wheels, Amazon SpongeBob, Patrick Star).
- **OCR** (`cardocr.py`) for plain text cards; fuzzy ratio ≥ 0.8 is a hit.
- **Logo template** (`cardmatch.py`) when the card moves around per episode (Power Rangers).
- **Subtitles** (`subsmatrix.py`; TF-IDF vs Sonarr overviews for whole seasons) when there are no cards
  (SuperKitties, Curious George, Trolls). Every such file had an English subtitle track.
- **Running time arithmetic**: torrent length vs sum of library singles (exact to the second when the
  singles were split from that file); ~24-min files in 11-min slots are two stories.
- **Byte/FLAC checks**: identical size+duration ⇒ same file; FLAC STREAMINFO MD5 ⇒ same audio under new tags.

## Gotchas learned the hard way
- The splitter skips files with a done record. Re-split after a re-import: move the stale done record aside
  (`libdecide.py --redo`). Old approvals are keyed by the old filename and don't carry over.
- Heal imports anything with an approval on its next 10-min run (move mode). If outputs vanish from
  `split-library`, check the library — they were probably imported.
- Dirs created as `sam` with umask 022 break the splitter/Sonarr (`Permission denied`,
  `UnauthorizedAccessException`): `chmod g+w` (2775, group media) anything you create under the stores.
- A failed split leaves an error done record that blocks retries: delete it after fixing the cause.
- `pkill -f pattern` over ssh can kill your own ssh session if the pattern appears in the command line.
- Deluge download paths in the container are `/data/...` = `/AnomalyRealm/media/downloads/...`.
- `untagged_imports` in the music library is a symlink to `~/NewMusic` (a Syncthing folder) on the NVMe.
- `bin/media-health` is a bash makeWrapper; the python entrypoint is `.media-health-wrapped` (mh-wrap.sh handles it).
- Sonarr ManualImport scans the file's whole folder: a loose file in `completed/sonarr` times out — stage
  it in its own group-writable folder under `downloads/split/` (`splitimport.py` refuses crowded folders).
- Arr MCP: `get_queue` takes `kind`/`category`/`detail`, not `service`; big results are saved to a file — use jq.
