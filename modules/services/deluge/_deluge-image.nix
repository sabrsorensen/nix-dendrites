{ pkgs }:
# linuxserver's Deluge image with libtorrent 2.0.16 swapped in. Up to 2.0.15 a
# listen-socket change (here: gluetun reconnecting the VPN) leaves trackers on
# stale sockets and the session thread spins one core forever
# (arvidn/libtorrent#9209, fixed in 2.0.16 by 0a49da5d07). linuxserver pins
# 2.0.13; the swap copies the same by275/libtorrent build artifacts their
# Dockerfile does, just a newer tag on the same Alpine release.
let
  tag = "2.2.0-ls388";
  libtorrentTag = "2.0.16-alpine3.23";

  base = pkgs.dockerTools.pullImage {
    imageName = "lscr.io/linuxserver/deluge";
    imageDigest = "sha256:52314116ba684ae5cdcbd380758be2a5f7cc866b4235f44ba7af8ff7c35c42b7";
    hash = "sha256-2feoaJPU6dVL1/rPAhgz0s2LIS8HGSvJnOKLtjnBLzU=";
    finalImageName = "lscr.io/linuxserver/deluge";
    finalImageTag = tag;
  };

  libtorrentImage = pkgs.dockerTools.pullImage {
    imageName = "ghcr.io/by275/libtorrent";
    imageDigest = "sha256:a9080fa1b0031e40083c363b175f5047d35e61b478b2f2095ae5dedc60e549ce";
    hash = "sha256-x2ASXrblenSGHXcNPE3AyYNsWWa31zor2BoQOWP98lE=";
    finalImageName = "ghcr.io/by275/libtorrent";
    finalImageTag = libtorrentTag;
  };

  # Same paths as the Dockerfile's COPY --from=libtorrent lines.
  libtorrent =
    pkgs.runCommand "libtorrent-${libtorrentTag}-files" { nativeBuildInputs = [ pkgs.jq ]; }
      ''
        mkdir image layers
        tar -xf ${libtorrentImage} -C image
        for layer in $(jq -r '.[0].Layers[]' image/manifest.json); do
          tar -xf "image/$layer" -C layers
        done
        build=layers/libtorrent-build/usr/lib
        mkdir -p $out/usr/lib $out/lsiopy/lib
        cp -a $build/libtorrent-rasterbar.so* $out/usr/lib/
        cp -a $build/python3.12 $out/lsiopy/lib/
      '';
in
pkgs.dockerTools.buildImage {
  name = "localhost/deluge";
  tag = "${tag}-libtorrent-${libtorrentTag}";
  fromImage = base;
  copyToRoot = libtorrent;
  # buildImage doesn't carry the base Entrypoint over; without /init (s6) the
  # container starts nothing. Copied from the base image's config on a bump.
  config = {
    Entrypoint = [ "/init" ];
    Env = [
      "PATH=/lsiopy/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
      "PS1=$(whoami)@$(hostname):$(pwd)\\$ "
      "HOME=/root"
      "TERM=xterm"
      "S6_CMD_WAIT_FOR_SERVICES_MAXTIME=0"
      "S6_VERBOSITY=1"
      "S6_STAGE2_HOOK=/docker-mods"
      "VIRTUAL_ENV=/lsiopy"
      "LSIO_FIRST_PARTY=true"
      "PYTHON_EGG_CACHE=/config/plugins/.python-eggs"
      "TMPDIR=/run/deluged-temp"
    ];
    ExposedPorts = {
      "58846/tcp" = { };
      "58946/tcp" = { };
      "58946/udp" = { };
      "8112/tcp" = { };
    };
    Volumes."/config" = { };
    WorkingDir = "/";
  };
}
