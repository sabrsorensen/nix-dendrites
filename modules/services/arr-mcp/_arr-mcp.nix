{
  cfg,
  config,
  containerGid,
  containerUid,
  lib,
  localAddr,
  serviceName,
  ...
}:
{
  users.groups.${serviceName}.gid = containerGid;
  users.users.${serviceName} = {
    isSystemUser = true;
    group = serviceName;
    uid = containerUid;
  };
  my.localDns.records = [ { hostname = cfg.hostName; } ];
  # arr-mcp has its own UI login and bearer-token auth on /mcp; until the
  # setup page is completed, whoever loads it first owns the instance.
  my.caddy.virtualHosts."${cfg.hostName}.{$DOMAIN}".routes = [
    ''
      reverse_proxy /* ${localAddr}
    ''
  ];
  systemd.tmpfiles.rules = [
    "d ${cfg.dataDir} 0750 ${serviceName} ${serviceName} -"
  ];
  virtualisation.oci-containers.containers.${serviceName} = {
    image = "ghcr.io/bardesss/arr-mcp:2.5.0";
    autoStart = true;
    environment = {
      PUID = lib.toString config.users.users.${serviceName}.uid;
      PGID = lib.toString config.users.groups.${serviceName}.gid;
      TZ = config.time.timeZone;
    };
    volumes = [ "${cfg.dataDir}:/config:rw" ];
    ports = [ "${localAddr}:6060/tcp" ];
    log-driver = "journald";
    extraOptions = [
      "--network-alias=${serviceName}"
      "--health-cmd=wget -qO- http://localhost:6060/healthz >/dev/null || exit 1"
      "--health-interval=30s"
      "--health-timeout=5s"
      "--health-retries=3"
      "--health-start-period=20s"
    ];
  };
}
