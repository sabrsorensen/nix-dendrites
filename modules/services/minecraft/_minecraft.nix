{
  config,
  lib,
  pkgs,
  ...
}:
let
  # Bedrock's NetherNet transport needs TCP (signaling) and UDP (WebRTC) on the
  # same port. Geyser and BedrockConnect both listen on 19132 inside their
  # containers; Geyser is published on host port 19133.
  geyserPort = 19133;

  # 1.26.70+ consoles require HTTPS signaling. On Caddy hosts, Caddy terminates
  # TLS for minecraft.{$DOMAIN}:19133 (DNS-01 cert, LAN-resolved via localDns)
  # and proxies to Geyser's plain-HTTP signaling, published on loopback only.
  # WebRTC stays UDP 19133. BedrockConnect's custom_servers.json must point at
  # minecraft.<domain>:19133 (the hostname, so the cert matches).
  httpsSignaling = config.my.host.services.caddy;
  geyserSignalingPort = 19136;

  # Geyser's built-in signaling hands clients its own addresses as WebRTC
  # candidates. Inside the container those are the podman bridge IP and a
  # STUN-discovered public address, neither of which a LAN client can reach,
  # so advertise the host's LAN address and published port instead.
  # PATCH_DEFINITIONS pointing at a directory expects one bare {file, ops}
  # definition per file; the {patches = [...]} patch-set wrapper is rejected.
  geyserPatches = pkgs.writeTextDir "geyser.json" (
    builtins.toJSON {
      file = "/data/plugins/Geyser-Spigot/config.yml";
      ops = [
        {
          "$set" = {
            path = "$.bedrock.signaling['advertise-addresses']";
            value = [ "${config.my.host.address}:${toString geyserPort}" ];
          };
        }
      ];
    }
  );

  javaServerName = "Hendoboom Zone";
  javaPort = 25565;
in
{
  my.localDns.records = lib.optional httpsSignaling { hostname = "minecraft"; };
  my.caddy.virtualHosts = lib.optionalAttrs httpsSignaling {
    "minecraft.{$DOMAIN}:${toString geyserPort}".routes = [
      ''
        reverse_proxy 127.0.0.1:${toString geyserSignalingPort}
      ''
    ];
  };
  # Caddy would also bind UDP 19133 for HTTP/3, stealing Geyser's WebRTC port.
  services.caddy.globalConfig = lib.mkIf httpsSignaling ''
    servers :${toString geyserPort} {
      protocols h1 h2
    }
  '';
  networking.firewall = {
    allowedTCPPorts = [
      19132
      geyserPort
      javaPort
    ];
    allowedUDPPorts = [
      19132
      geyserPort
    ];
  };
  # Disabled: no spare Microsoft account; Switch joins via a public BedrockConnect
  # friend bot instead. Never point this at a real account with default
  # friend-sync settings: expiry unfriends anyone not seen in 15 days.
  # # MCXboxBroadcast writes its config.yml and Xbox auth cache here, as the
  # # image's `app` user (1001); its /opt/app home is 0750, so it must run as that.
  # systemd.tmpfiles.settings."10-mc-xbox" = lib.mkIf httpsSignaling {
  #   "/opt/minecraft/mcxboxbroadcast".d = {
  #     user = "1001";
  #     group = "1001";
  #     mode = "0755";
  #   };
  # };
  virtualisation.oci-containers.containers = {
    # # 1.26.70 consoles reject the DNS-hijack route into BedrockConnect (they
    # # open TLS to the real featured-server hostname), so reach it through an
    # # Xbox Live friend instead: this account shows BedrockConnect as a joinable
    # # friend session. Host networking makes the standalone default target,
    # # 127.0.0.1:19132, BedrockConnect. One Microsoft account per instance, so
    # # only on the HTTPS-signaling host. First start: follow the device-code
    # # login printed in `journalctl -u podman-mc-xbox`, then friend the account.
    # mc-xbox = lib.mkIf httpsSignaling {
    #   image = "ghcr.io/mcxboxbroadcast/standalone:latest";
    #   pull = "newer";
    #   volumes = [ "/opt/minecraft/mcxboxbroadcast:/opt/app/config:rw" ];
    #   log-driver = "journald";
    #   extraOptions = [ "--network=host" ];
    # };
    mc-bc = {
      image = "pugmatt/bedrock-connect";
      pull = "newer";
      volumes = [
        "/opt/minecraft/bedrock-connect/config.yml:/docker/brc/config.yml:rw"
        "/opt/minecraft/bedrock-connect/custom_servers.json:/app/custom_servers.json:rw"
        "/opt/minecraft/bedrock-connect/players:/app/players:rw"
      ];
      # Host networking so BedrockConnect's NetherNet signaling advertises the
      # host's LAN address (it has no advertise-address setting); it binds
      # TCP+UDP 19132 directly.
      log-driver = "journald";
      extraOptions = [ "--network=host" ];
    };
    mc-java = {
      image = "itzg/minecraft-server";
      pull = "newer";
      environment = {
        EULA = "TRUE";
        SERVER_NAME = javaServerName;
        TYPE = "PAPER";
        TZ = "America/Boise";
        VERSION = "LATEST";
        PLUGINS = "https://download.geysermc.org/v2/projects/geyser/versions/latest/builds/latest/downloads/spigot
          https://download.geysermc.org/v2/projects/floodgate/versions/latest/builds/latest/downloads/spigot
          ";
        PATCH_DEFINITIONS = "/patches";
        MODRINTH_PROJECTS = "magnetic";
        HANGAR_PROJECTS = "
        JReiProxyServer
        ViaVersion
        ViaBackwards
        ";
      };
      volumes = [
        "/opt/minecraft/minecraft-server/data:/data:rw"
        "${geyserPatches}:/patches:ro"
      ];
      ports = [
        "${toString javaPort}:25565/tcp"
        (
          if httpsSignaling then
            "127.0.0.1:${toString geyserSignalingPort}:19132/tcp"
          else
            "${toString geyserPort}:19132/tcp"
        )
        "${toString geyserPort}:19132/udp"
      ];
      log-driver = "journald";
      extraOptions = [ "--network-alias=mc-java" ];
    };
  };
}
