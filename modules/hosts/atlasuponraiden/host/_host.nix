{
  inputs,
  network,
}:
{
  hostModule = {
    networking.hostName = "AtlasUponRaiden";
    my.host = {
      name = "AtlasUponRaiden";
      address = network.atlasuponraiden;
      formFactor = "server";
      home.enable = true;
      roles = {
        server = true;
        builder = true;
      };
      features = {
        # System
        firmware = true;
        nix-ld = true;
        unitFailureAlerts = true;

        # Containers
        docker = true;
        podman = true;

        # Shell and terminal
        atuin = true;

        # Personal apps and storage
        gdrive = true;

        # Media
        beets = true;
        demlo = true;

        # Local LLM
        ollama = true;
        pi = true;
      };
      services = {
        ankerctl = true;
        airsonic = true;
        apprise = true;
        arrMcp = true;
        arrSync = true;
        attic = true;
        autobrr = true;
        atuinServer = true;
        bazarr = true;
        caddy = true;
        calibreWeb = true;
        deluge = true;
        flaresolverr = true;
        gonic = false;
        gotify = true;
        hawkbit = true;
        immich = true;
        jellyfin = true;
        kosync = true;
        mealie = true;
        mediaHealth = true;
        minecraft = true;
        moria = true;
        monitoring = true;
        plex = true;
        profilarr = true;
        prowlarr = true;
        radarr = true;
        recallHub = true;
        sonarr = true;
        ntfy = true;
        nextcloud = true;
        organizr = true;
        samba = true;
        scrutiny = true;
        syncthing = true;
      };
    };
    my.kosync.allowRegistration = false;
    my.nextcloud.dataDir = "/AnomalyRealm/nextcloud";
    users.users.sam = {
      extraGroups = [ "dialout" ];
      openssh.authorizedKeys.keyFiles = [
        "${inputs.nix-secrets}/ssh-keys/kamino/atlas.pub"
        "${inputs.nix-secrets}/ssh-keys/pabu/atlas.pub"
        "${inputs.nix-secrets}/ssh-keys/no-phone/atlas.pub"
        "${inputs.nix-secrets}/ssh-keys/zaphodbeeblebrox/atlas.pub"
      ];
    };
    my.localDns.records = [ { hostname = "atlas"; } ];
    my.deployment = {
      canDeployRemotely = true;
      enableRemoteUser = true;
      localFlakePath = "/home/sam/src/nix-dendrites";
      sleepy = false;
      authorizedKeyFiles = [
        "${inputs.nix-secrets}/ssh-keys/kamino/atlas_nix.pub"
        "${inputs.nix-secrets}/ssh-keys/pabu/atlas_nix.pub"
        "${inputs.nix-secrets}/ssh-keys/zaphodbeeblebrox/atlas_nix.pub"
        "${inputs.nix-secrets}/ssh-keys/naboo/atlas_nix.pub"
        "${inputs.nix-secrets}/ssh-keys/nevarro/atlas_nix.pub"
      ];
    };
    # Restart by itself after a freeze (2026-12-02: hung with nothing logged). systemd feeds the chipset
    # watchdog (iTCO_wdt); a kernel panic reboots after 30 s instead of waiting for someone.
    systemd.settings.Manager = {
      RuntimeWatchdogSec = "60s";
      RebootWatchdogSec = "10min";
    };
    # Dec 6/9: the watchdog didn't always bring it back (one freeze sat 8 h), so also panic, and
    # hence reboot, on lockups the kernel can see itself (a core stuck with interrupts off or on).
    boot.kernel.sysctl = {
      "kernel.panic" = 30;
      "kernel.hardlockup_panic" = 1;
      "kernel.softlockup_panic" = 1;
    };
    my.immich.mediaLocation = "/AnomalyRealm/media/photos";
    my.media = {
      dataRoot = "/AnomalyRealm/media";
      dnsServers = [
        network.nevarro
        network.naboo
      ];
      containerIdentities = {
        airsonic = {
          uid = 2101;
          gid = 2096;
        };
        deluge = {
          uid = 2102;
          gid = 2096;
        };
        organizr = {
          uid = 2103;
          gid = 2096;
        };
        plex = {
          uid = 2104;
          gid = 2096;
        };
        profilarr = {
          uid = 2105;
          gid = 2096;
        };
        tautulli = {
          uid = 2106;
          gid = 2096;
        };
        hawkbit = {
          uid = 2201;
          gid = 2096;
        };
      };
    };
    my.monitoring = {
      basicAuthPasswordEnvVar = "SCRUTINY_PASSWORD";
      nodeTargets = [
        "naboo"
        "nevarro"
      ];
      blockyTargets = [
        "naboo"
        "nevarro"
      ];
      smartctlTargets = [
        "naboo"
        "nevarro"
      ];
    };
  };
}
