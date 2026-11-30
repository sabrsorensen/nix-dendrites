{
  config,
  cfg,
  domain,
  plexIdentity,
  tautulliIdentity,
  toInt,
  ...
}:
{
  users.users = {
    plex = {
      isSystemUser = true;
      group = "media";
      uid = toInt plexIdentity.uid;
    };
    kitana = {
      isSystemUser = true;
      group = "media";
    };
    tautulli = {
      isSystemUser = true;
      group = "media";
      uid = toInt tautulliIdentity.uid;
    };
  };
  my.localDns.records = [ { hostname = cfg.hostName; } ];
  # With host networking these are no longer published by podman (which bypassed the firewall).
  # 1900/udp (DLNA) is already open on Atlas.
  networking.firewall = {
    allowedTCPPorts = [
      3005
      8324
      32400
      32469
    ];
    allowedUDPPorts = [
      32410
      32412
      32413
      32414
    ];
  };
  my.caddy.apexRoutes = [
    ''
      redir /tautulli /tautulli/
      route /tautulli/* {
        filter {
          content_type text/html.*
          search_pattern </head>
          replacement "<link rel='stylesheet' type='text/css' href='https://theme-park.dev/css/base/tautulli/aquamarine.css'></head>"
        }
        reverse_proxy /tautulli/* 127.0.0.1:8181 {
          header_up -Accept-Encoding
        }
      }
      redir /kitana /kitana/
      reverse_proxy /kitana/* 127.0.0.1:31337
    ''
  ];
  my.caddy.virtualHosts."${cfg.hostName}.{$DOMAIN}".routes = [
    ''
      filter {
        content_type text/html.*
        search_pattern </head>
        replacement "<link rel='stylesheet' type='text/css' href='https://theme-park.dev/css/base/plex/aquamarine.css'></head>"
      }
      reverse_proxy /* 127.0.0.1:32400 {
        header_up -Accept-Encoding
      }
    ''
  ];
  virtualisation.oci-containers.containers = {
    plex = {
      image = "lscr.io/linuxserver/plex:version-1.43.5.11079-b3b13e506";
      autoStart = true;
      environment = {
        ADVERTISE_IP = "https://${cfg.hostName}.${domain}/";
        PUID = toString config.users.users.plex.uid;
        PGID = toString config.users.groups.media.gid;
        PLEX_UID = toString config.users.users.plex.uid;
        PLEX_GID = toString config.users.groups.media.gid;
        PLEX_CLAIM = "";
        TZ = config.time.timeZone;
        VERSION = "docker";
      };
      volumes = [
        "${config.my.media.dataRoot}:/data:rw"
        "/dev/shm/:/transcode:rw"
        "/etc/localtime:/etc/localtime:ro"
        "${config.my.media.configRoot}/plex:/config:rw"
      ];
      labels."com.centurylinklabs.watchtower.enable" = "false";
      log-driver = "journald";
      extraOptions = [
        "--device=/dev/dri:/dev/dri:rwm"
        "--hostname=plex"
        # Host networking: on the podman bridge Plex only knew its container address, so TVs fell
        # back to the Caddy URL and arrived from the bridge gateway (10.88.0.1) - Plex counted them
        # as remote and applied the remote bitrate cap, forcing transcodes.
        "--network=host"
        "--health-cmd=curl --fail http://localhost:32400/identity || exit 1"
        "--health-interval=10s"
        "--health-retries=5"
        "--health-start-period=60s"
        "--health-timeout=10s"
      ];
    };
    tautulli = {
      image = "ghcr.io/sabrsorensen/tautulli-deluge";
      login = {
        registry = "ghcr.io";
        username = "sabrsorensen";
        passwordFile = config.sops.secrets.ghcr_token.path;
      };
      autoStart = true;
      environment = {
        PUID = toString config.users.users.tautulli.uid;
        PGID = toString config.users.groups.media.gid;
        TZ = config.time.timeZone;
      };
      volumes = [
        "/etc/localtime:/etc/localtime:ro"
        "${config.my.media.configRoot}/plex/Library/Application Support/Plex Media Server/Logs/:/plex_logs:rw"
        "${config.my.media.configRoot}/tautulli:/config:rw"
      ];
      ports = [ "127.0.0.1:8181:8181/tcp" ];
      labels."com.centurylinklabs.watchtower.enable" = "true";
      log-driver = "journald";
      extraOptions = [
        "--network-alias=tautulli"
        "--health-cmd=curl --fail http://localhost:8181 || exit 1"
        "--health-interval=10s"
        "--health-retries=5"
        "--health-start-period=30s"
        "--health-timeout=10s"
      ];
    };
    kitana = {
      image = "pannal/kitana";
      autoStart = true;
      volumes = [
        "/etc/localtime:/etc/localtime:ro"
        "${config.my.media.configRoot}/kitana:/app/data:rw"
      ];
      ports = [ "127.0.0.1:31337:31337/tcp" ];
      cmd = [
        "-B"
        "0.0.0.0:31337"
        "-p"
        "/kitana"
        "-P"
      ];
      labels."com.centurylinklabs.watchtower.enable" = "true";
      log-driver = "journald";
      extraOptions = [
        "--network-alias=kitana"
        "--health-cmd=curl --fail http://localhost:31337/kitana/ || exit 1"
        "--health-interval=10s"
        "--health-retries=5"
        "--health-start-period=15s"
        "--health-timeout=10s"
      ];
    };
  };
}
