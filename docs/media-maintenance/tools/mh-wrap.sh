#!/usr/bin/env bash
# Usage (on Atlas): mh-wrap.sh SCRIPT.py [NAME]
# Makes /tmp/mh-NAME, an executable that runs SCRIPT.py with the deployed media-health package importable
# (media_health.config/store/media/arr) and the same PATH as the splitter unit (ffmpeg, mkvmerge, tesseract...).
#
# Scripts that only touch the stores/files can run as sam directly:      /tmp/mh-NAME [args]
# Scripts that call Sonarr/Radarr need the API keys -> the user runs:
#   ssh -t AtlasUponRaiden 'sudo systemd-run -q --wait --pipe -p User=media-health -p Group=media -p UMask=0002 \
#        -p EnvironmentFile=/run/secrets/media-health_env /tmp/mh-NAME [args]'
# Never copy keys into files; they live only in sops (/run/secrets/media-health_env).
set -euo pipefail
src=$(readlink -f "$1"); name=${2:-$(basename "$1" .py)}
unit=media-health-splitter-library
bin=$(systemctl show "$unit" -p ExecStart --value | grep -oE '/nix/store/[^ ;]*/bin/media-health' | head -1)
# bin/media-health is a makeWrapper bash launcher: it prepends the tool dirs (ffmpeg, mkvmerge, tesseract...) to
# PATH - the unit's own PATH has only coreutils etc. The python entrypoint (site/sys.path setup) is beside it.
launcher=$bin
[ -f "$(dirname "$bin")/.media-health-wrapped" ] && bin=$(dirname "$bin")/.media-health-wrapped
head -1 "$bin" | grep -q python || { echo "no python entrypoint found at $bin" >&2; exit 1; }
tools=$(grep -oE "^PATH='[^']+'" "$launcher" | sed -E "s/^PATH='([^']+)'/\1/" | tac | paste -sd:)
path=$tools:$(systemctl show "$unit" -p Environment --value | tr ' ' '\n' | sed -n 's/^PATH=//p')
out=/tmp/mh-$name
head -3 "$bin" > "$out"                       # shebang + coding + site/sys.path setup of the packaged entrypoint
cat >> "$out" <<EOF
import os; os.environ["PATH"] = "$path:" + os.environ.get("PATH", "")
sys.argv[0] = "$out"; exec(compile(open("$src").read(), "$src", "exec")); raise SystemExit
EOF
chmod 755 "$out"
echo "$out -> $src"
