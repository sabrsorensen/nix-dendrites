#!/usr/bin/env bash
# Usage: joinparts.sh OUT.mkv PART1 PART2 [PART3...]
# Lossless join of a multi-part special (e.g. CatDog "Great Parent Mystery" Parts 1-3 -> one S00E01 file)
# with mkvmerge append, then checks: duration = sum of parts, chapters carried over, no decode errors
# across each join. Parts must share codec/resolution/fps/audio layout (the script compares them first).
# Put OUT in the split-library tree (group-writable dir!) and import it with splitimport.py "files".
set -euo pipefail
out=$1; shift
FF=$(command -v ffmpeg || ls -d /nix/store/*-ffmpeg-*-bin/bin/ffmpeg | head -1); FP=${FF%ffmpeg}ffprobe
MKV=$(command -v mkvmerge || ls -d /nix/store/*-mkvtoolnix-*/bin/mkvmerge | head -1)
[ -e "$out" ] && { echo "exists: $out"; exit 1; }
sig() { "$FP" -v error -show_entries stream=codec_type,codec_name,width,height,r_frame_rate,sample_rate,channels -of csv=p=0 "$1" | tr '\n' ' '; }
first=$(sig "$1"); for p in "$@"; do [ "$(sig "$p")" = "$first" ] || { echo "stream layout differs: $p"; exit 1; }; done
args=("$1"); shift_parts=("${@:2}"); for p in "${shift_parts[@]}"; do args+=(+ "$p"); done
mkdir -p "$(dirname "$out")"; chmod g+w "$(dirname "$out")" 2>/dev/null || true
nice -n 19 ionice -c3 "$MKV" -q -o "$out" "${args[@]}"
total=0; joins=(); for p in "$@"; do d=$("$FP" -v error -show_entries format=duration -of csv=p=0 "$p"); total=$(awk "BEGIN{print $total+$d}"); joins+=("$total"); done
echo "joined $("$FP" -v error -show_entries format=duration -of csv=p=0 "$out")s (parts sum ${total}s)"
echo "chapters: $("$FP" -v error -show_entries chapter=start_time -of csv=p=0 "$out" | tr '\n' ' ')"
for j in "${joins[@]:0:${#joins[@]}-1}"; do
  s=$(awk "BEGIN{print $j-10}"); n=$("$FF" -v error -ss "$s" -t 20 -i "$out" -f null - 2>&1 | grep -vcE 'monoton|Application provided' || true)
  echo "join at ${j}s: $n decode errors"
done
