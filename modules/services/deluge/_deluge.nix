{
  cfg,
  config,
  delugeIdentity,
  groupName,
  lib,
  localAddr,
  mediaCfg,
  pkgs,
  serviceName,
  ...
}:
let
  toInt = value: if builtins.isInt value then value else builtins.fromJSON value;
  delugeImage = import ./_deluge-image.nix { inherit pkgs; };
  configDir = "${mediaCfg.configRoot}/${serviceName}";
  # Copies Deluge's torrent list aside. Deluge rewrites torrents.state with no check that it
  # still holds every torrent, and a stop cut short (2026-12-09: s6 "unable to talk to
  # shutdownd" during a reboot) saved a list that lost all 460 torrents. Its own archive only
  # triggers on a bad shutdown it can detect, so keep our own: before each stop (the list from
  # the last periodic save, at most 200 s old) and before each start. Never blocks the unit.
  backupState = pkgs.writeShellScript "deluge-backup-state" ''
    state=${configDir}/state
    backups=${configDir}/state-backups
    [ -s "$state/torrents.state" ] || exit 0
    install -d -m 0750 -o ${serviceName} -g ${groupName} "$backups"
    dest="$backups/$(date +%Y-%m-%dT%H-%M-%S)-$1"
    install -d -m 0750 -o ${serviceName} -g ${groupName} "$dest"
    cp -p "$state"/torrents.state "$state"/torrents.fastresume "$dest"/ 2>/dev/null
    # Keep the newest 30.
    ls -1d "$backups"/*/ | sort | head -n -30 | xargs -r rm -rf --
    exit 0
  '';
in
{
  warnings = [
    ''
      deluge: running a locally built image (${delugeImage.imageName}:${delugeImage.imageTag}) with
      libtorrent 2.0.16 swapped in; linuxserver pins 2.0.13, whose session thread spins a core
      after every gluetun VPN reconnect (arvidn/libtorrent#9209). Watchtower can't update it.
      Return to the stock lscr.io/linuxserver/deluge image (and its watchtower label) in
      modules/services/deluge/_deluge.nix once this prints 2.0.16 or newer:
        gh api repos/linuxserver/docker-deluge/contents/Dockerfile --jq .content | base64 -d | grep by275/libtorrent
    ''
  ];
  users.users.${serviceName} = {
    isSystemUser = true;
    group = groupName;
    uid = toInt delugeIdentity.uid;
  };
  my.caddy.apexRoutes = [
    ''
      import drop_scanners deluge
      redir /${cfg.pathSegment} /${cfg.pathSegment}/
      route /${cfg.pathSegment}/* {
        uri strip_prefix /${cfg.pathSegment}
        filter {
          content_type text/html.*
          search_pattern </head>
          replacement "<link rel='stylesheet' type='text/css' href='https://theme-park.dev/css/base/${serviceName}/aquamarine.css'></head>"
        }
        reverse_proxy ${localAddr} {
          header_up X-Deluge-Base "/${cfg.pathSegment}"
          header_down X-Frame-Options SAMEORIGIN
        }
      }
    ''
  ];
  virtualisation.oci-containers.containers = {
    deluge = {
      autoStart = true;
      capabilities = { };
      dependsOn = [ "gluetun" ];
      devices = [ ];
      environment = {
        # warning, not error: a torrent Deluge fails to load at startup is logged as a warning.
        "DELUGE_LOGLEVEL" = "warning";
        # deluged writes torrents.state/fastresume on SIGTERM; with many
        # torrents that outlasts s6-overlay's default 3s grace and the
        # truncated state makes Deluge forget every torrent on next start.
        # Keep this under --stop-timeout below.
        "S6_SERVICES_GRACETIME" = "240000";
        "PUID" = lib.toString config.users.users.${serviceName}.uid;
        "PGID" = lib.toString config.users.groups.${groupName}.gid;
        "TZ" = config.time.timeZone;
        # Group-writable downloads: with fs.protected_hardlinks=1, Sonarr/Radarr (other users in
        # the media group) may only hardlink files they can write; with 022 every import was a copy.
        "UMASK" = "002";
      };
      extraOptions = [
        "--health-cmd=curl --fail http://localhost:8112 || exit 1"
        "--health-interval=10s"
        "--health-retries=5"
        "--health-start-period=5s"
        "--health-timeout=10s"
        "--network=container:gluetun"
        # Podman's default 10s before SIGKILL; stays under TimeoutStopSec.
        "--stop-timeout=270"
      ];
      # No watchtower label: it would try to pull this local image from a registry.
      image = "${delugeImage.imageName}:${delugeImage.imageTag}";
      imageFile = delugeImage;
      log-driver = "journald";
      networks = [ ];
      ports = [ ];
      volumes = [
        "${mediaCfg.configRoot}/${serviceName}:/config"
        "${mediaCfg.dataRoot}/downloads:/data"
        "${mediaCfg.dataRoot}/autoadd:/autoadd"
        "/etc/localtime:/etc/localtime:ro"
      ];
    };
    gluetun = {
      autoStart = true;
      capabilities = {
        "NET_ADMIN" = true;
        "NET_RAW" = true;
      };
      devices = [ "/dev/net/tun:/dev/net/tun" ];
      environment = {
        "VPN_SERVICE_PROVIDER" = "custom";
        "VPN_TYPE" = "wireguard";
      };
      extraOptions = [ "--network-alias=gluetun" ];
      image = "ghcr.io/qdm12/gluetun:v3.41.1";
      labels."com.centurylinklabs.watchtower.enable" = "true";
      log-driver = "journald";
      networks = [ mediaCfg.podmanNetwork ];
      ports = [ "${localAddr}:8112/tcp" ];
      volumes = [
        "${mediaCfg.configRoot}/gluetun:/gluetun:rw"
        "${mediaCfg.configRoot}/gluetun/tmp:/tmp/gluetun:rw"
      ];
    };
  };
  # preStop is the unit's ExecStop (podman stop), so mkBefore runs the backup first.
  systemd.services."podman-deluge".preStop = lib.mkBefore "${backupState} before-stop || true";
  systemd.services."podman-deluge".preStart = lib.mkBefore "${backupState} before-start || true";
  systemd.services."podman-deluge".serviceConfig.TimeoutStopSec = lib.mkForce 300;
  systemd.services."podman-deluge".after = [ "podman-network-media.service" ];
  systemd.services."podman-deluge".requires = [ "podman-network-media.service" ];
  systemd.services."podman-gluetun".after = [ "podman-network-media.service" ];
  systemd.services."podman-gluetun".requires = [ "podman-network-media.service" ];
}
