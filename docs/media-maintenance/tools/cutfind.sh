#!/usr/bin/env bash
# Usage: cutfind.sh VIDEO [WINDOW_START WINDOW_LEN]
# Candidate story boundaries in a joined file: black screens (blackdetect) and hard scene changes in a window
# (default: the middle 40 % of the file), plus chapter marks. Then confirm with framesheet.sh: the right cut is
# the one immediately followed by story 2's title card - NOT simply the longest black near the middle
# (wrong cuts have landed at 42-43 % inside a story).
set -euo pipefail
f=$1
FF=$(command -v ffmpeg || ls -d /nix/store/*-ffmpeg-*-bin/bin/ffmpeg | head -1); FP=${FF%ffmpeg}ffprobe
dur=$("$FP" -v error -show_entries format=duration -of csv=p=0 "$f")
a=${2:-$(awk "BEGIN{print $dur*0.30}")}; n=${3:-$(awk "BEGIN{print $dur*0.40}")}
echo "duration $dur  window $a +$n"
echo "chapters: $("$FP" -v error -show_entries chapter=start_time -of csv=p=0 "$f" | tr '\n' ' ')"
echo -n "blacks:   "; nice "$FF" -v info -ss "$a" -t "$n" -i "$f" -vf "blackdetect=d=0.2:pix_th=0.10" -an -f null - 2>&1 \
  | grep -oE 'black_start:[0-9.]+ black_end:[0-9.]+' | awk -F'[: ]' -v o="$a" '{printf "%.2f-%.2f ", $2+o, $4+o}'; echo
echo -n "scenes:   "; nice "$FF" -v info -ss "$a" -t "$n" -i "$f" -vf "select=gt(scene\,0.35),showinfo" -an -f null - 2>&1 \
  | grep -oE 'pts_time:[0-9.]+' | awk -F: -v o="$a" '{printf "%.2f ", $2+o}'; echo
