#!/usr/bin/env bash
# Usage: framesheet.sh OUT.png VIDEO START END STEP [TILE_COLUMNS] [FRAME_WIDTH]
# Contact sheet of frames START..END every STEP seconds, each stamped with its timestamp.
# The workhorse for title-card checks: look for story 2's card right after a candidate cut, and read
# story names off cards when filenames/slots can't be trusted. Copy the PNG locally and view it.
#   framesheet.sh /tmp/a.png ep.mkv 694 709 1          # around a cut, 1 s apart
#   framesheet.sh /tmp/b.png ep.mkv 520 760 6 8 240    # scan the middle of a joined file for a card
set -euo pipefail
out=$1 f=$2 a=$3 b=$4 s=$5 tile=${6:-6} w=${7:-320}
ff() { command -v "$1" || ls -d /nix/store/*-"$2"*/bin/"$1" 2>/dev/null | head -1; }
FFMPEG=$(ff ffmpeg ffmpeg-); MAGICK=$(ff magick imagemagick-)
# any DejaVu Bold in the store (store paths change after GC), else fontconfig, else ffmpeg's default font
FONT=${FONT:-$(ls /nix/store/*dejavu*/share/fonts/truetype/DejaVuSans-Bold.ttf 2>/dev/null | head -1 || true)}
[ -n "$FONT" ] || FONT=$(fc-match -f '%{file}' 'DejaVu Sans:bold' 2>/dev/null || true)
ft=${FONT:+fontfile=$FONT:}
d=$(mktemp -d); trap 'rm -rf "$d"' EXIT
for t in $(seq "$a" "$s" "$b"); do
  "$FFMPEG" -v error -ss "$t" -i "$f" -frames:v 1 \
    -vf "scale=$w:-2,drawtext=${ft}text='$t':x=5:y=5:fontsize=22:fontcolor=yellow:box=1:boxcolor=black" \
    -y "$d/$(printf %09.2f "$t").png"
done
"$MAGICK" montage "$d"/*.png -tile "${tile}x" -geometry +2+2 -background black "$out"
echo "$out"
