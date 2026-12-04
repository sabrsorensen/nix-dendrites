{
  cfg,
  config,
  inputs,
  lib,
  pkgs,
  ...
}:
let
  pkg = pkgs.callPackage ./_package.nix { };
  root = config.my.media.dataRoot;
  stores = {
    downloads = "${root}/downloads/split";
    library = "${root}/downloads/split-library";
  };
  bin = "${pkg}/bin/media-health";
  secret = config.sops.secrets.media-health_env.path;

  settings = {
    data_root = root;
    inherit stores;
    roots = {
      downloads = "${root}/downloads/completed/sonarr";
      library = root;
    };
    instances = [
      {
        name = "sonarr";
        kind = "sonarr";
        url = "http://127.0.0.1:8989/${config.my.sonarr.pathSegment}";
        key_env = "SONARR_API_KEY";
      }
      {
        name = "sonarr4k";
        kind = "sonarr";
        url = "http://127.0.0.1:8990/sonarr4k";
        key_env = "SONARR4K_API_KEY";
      }
      {
        name = "radarr";
        kind = "radarr";
        url = "http://127.0.0.1:7878/${config.my.radarr.pathSegment}";
        key_env = "RADARR_API_KEY";
      }
      {
        name = "radarr4k";
        kind = "radarr";
        url = "http://127.0.0.1:7879/radarr4k";
        key_env = "RADARR4K_API_KEY";
      }
    ];
    tautulli_url = "http://127.0.0.1:8181/tautulli";
    gotify_url = cfg.gotifyUrl;
    probation = cfg.probation;
    auto_redownload = cfg.autoRedownload;
    btn_indexer_id = cfg.btnIndexerId;
    min_free_gb = cfg.minFreeGB;
    jobs = cfg.jobs;
    gpu_jobs = cfg.gpuJobs;
    governor_idle_minutes = cfg.governorIdleMinutes;
    governor_freeze_on = cfg.governorFreezeOn;
    theme_series = cfg.themeSeries;
    state_dir = "/var/lib/media-health";
  };

  # Every job: low CPU/IO priority, group-writable output, VAAPI access, secrets from sops.
  # `unit` holds unit-level settings (description, wantedBy), `service` goes into [Service].
  job =
    unit: service:
    unit
    // {
      after = [ "network-online.target" ];
      wants = [ "network-online.target" ];
      # print() straight to the journal; buffered output never shows up from a long-running service
      environment.PYTHONUNBUFFERED = "1";
      serviceConfig = {
        User = "media-health";
        Group = "media";
        SupplementaryGroups = [ "render" ];
        UMask = "0002";
        Nice = 15;
        IOSchedulingClass = "idle";
        EnvironmentFile = secret;
        StateDirectory = "media-health";
      }
      // service;
    };
  # Timer-started jobs are Type=exec, not oneshot: a oneshot stays "activating" while it runs, and
  # systemd refuses to freeze an activating unit - the governor couldn't pause them.
  task =
    description: script:
    job { inherit description; } {
      Type = "exec";
      ExecStart = script;
    };
  timer = onCalendar: {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = onCalendar;
      Persistent = true;
    };
  };
  # Units the governor freezes while someone is streaming.
  frozen = [
    "media-health-splitter.service"
    "media-health-splitter-library.service"
    "media-health-scan.service"
    "media-health-check.service"
    "media-health-heal.service"
  ];
in
{
  users.users.media-health = {
    isSystemUser = true;
    group = "media";
    extraGroups = [ "render" ];
  };

  sops.secrets.media-health_env = {
    owner = "media-health";
    group = "media";
    mode = "0400";
    format = "dotenv";
    sopsFile = "${inputs.nix-secrets}/env_files/media-health.env";
    key = "";
  };

  environment.etc."media-health/config.json".text = builtins.toJSON settings;
  environment.systemPackages = [ pkg ];

  # Stores and the fix staging area live on the media filesystem (renames, hardlinks); setgid so
  # laptops (via Samba, force group media) and the services share them.
  systemd.tmpfiles.rules = [
    "d ${stores.downloads} 2775 media-health media -"
    "d ${stores.library} 2775 media-health media -"
    "d ${root}/.media-health 2775 media-health media -"
  ];

  systemd.services = {
    media-health-splitter =
      job
        {
          description = "media-health: split approved and confident multi-episode downloads";
          wantedBy = [ "multi-user.target" ];
        }
        {
          ExecStart = "${bin} apply --store downloads --auto --watch";
          Restart = "always";
          RestartSec = 60;
        };
    media-health-splitter-library =
      job
        {
          description = "media-health: split approved multi-episode library files";
          wantedBy = [ "multi-user.target" ];
        }
        {
          ExecStart = "${bin} apply --store library --watch${lib.optionalString cfg.librarySplitAuto " --auto"}";
          Restart = "always";
          RestartSec = 60;
        };
    media-health-scan = task "media-health: nightly scan of new downloads and multi-episode library files" (
      pkgs.writeShellScript "media-health-scan" ''
        set -eu
        ${bin} scan --store downloads
        ${bin} episodes --store downloads
        ${bin} theme --store downloads
        # library files Sonarr has as multi-episode (imported packs) -> review in media-review
        list=/var/lib/media-health/library-multi.txt
        ${bin} library-list --out "$list"
        ${bin} scan --store library --list "$list"
        ${bin} episodes --store library --list "$list"
      ''
    );
    media-health-check = task "media-health: health and compatibility check of the libraries" "${bin} check";
    media-health-monitor = task "media-health: Plex playback problems from Tautulli" "${bin} monitor";
    media-health-heal = task "media-health: work the healing queue" "${bin} heal";
    media-health-digest = task "media-health: daily Gotify summary" "${bin} digest";

    # Root only to freeze/thaw the job units' cgroups; it talks to nothing but Tautulli and systemd.
    media-health-governor = {
      description = "media-health: freeze jobs while Plex is streaming";
      wantedBy = [ "multi-user.target" ];
      # Ordered after the job units, so a stop/restart of both in one transaction (deploys, back-out)
      # stops the governor first - it thaws everything on exit; a frozen unit can't be stopped.
      after = [ "network-online.target" ] ++ frozen;
      wants = [ "network-online.target" ];
      restartTriggers = [ pkg ];
      path = [ config.systemd.package ];
      environment.PYTHONUNBUFFERED = "1";
      serviceConfig = {
        ExecStart = "${bin} governor ${lib.concatStringsSep " " frozen}";
        EnvironmentFile = secret;
        Restart = "always";
        RestartSec = 30;
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        NoNewPrivileges = true;
      };
    };
  };

  systemd.timers = {
    media-health-scan = timer "02:00";
    media-health-check = timer "03:30";
    media-health-monitor = timer "*:0/15";
    media-health-heal = timer "*:0/10";
    media-health-digest = timer "08:00";
  };
}
