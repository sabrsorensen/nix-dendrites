{ inputs, ... }:
{
  flake.modules.nixos.media-health =
    args@{
      config,
      lib,
      pkgs,
      ...
    }:
    let
      cfg = config.my.mediaHealth;
      gotifyEnv = config.services.gotify.environment;
    in
    {
      options.my.host.services.mediaHealth = lib.mkEnableOption "media-health self-healing Plex library";

      options.my.mediaHealth = {
        probation = lib.mkOption {
          type = lib.types.bool;
          default = true;
          description = "Imports and re-downloads wait for approval in media-review.";
        };
        autoRedownload = lib.mkOption {
          type = lib.types.bool;
          default = false;
          description = "Grab replacements (BroadcasTheNet only) for broken files without asking.";
        };
        minFreeGB = lib.mkOption {
          type = lib.types.ints.positive;
          default = 3000;
          description = "Free space (GB) to leave on the media filesystem. Fixes wait below this: originals stay in the trash for 14 days.";
        };
        jobs = lib.mkOption {
          type = lib.types.ints.positive;
          default = 24;
          description = "CPU jobs for scanning and checking.";
        };
        gpuJobs = lib.mkOption {
          type = lib.types.ints.unsigned;
          default = 4;
          description = "Extra scan jobs decoding on the GPU (VAAPI); 0 turns it off.";
        };
        governorIdleMinutes = lib.mkOption {
          type = lib.types.number;
          default = 5;
          description = "Minutes without a Plex stream before frozen jobs resume.";
        };
        governorFreezeOn = lib.mkOption {
          type = lib.types.enum [
            "video_transcode"
            "any"
          ];
          default = "video_transcode";
          description = "Pause jobs only while Plex re-encodes video (direct plays are light), or for any stream.";
        };
        btnIndexerId = lib.mkOption {
          type = lib.types.int;
          default = 1;
          description = "Sonarr indexer id of BroadcasTheNet, the only indexer used automatically.";
        };
        librarySplitAuto = lib.mkOption {
          type = lib.types.bool;
          default = false;
          description = "Split confident multi-episode library files without review (imports still need approval in probation).";
        };
        themeSeries = lib.mkOption {
          type = lib.types.listOf lib.types.attrs;
          default = [
            {
              pattern = "SpongeBob.SquarePants.S0[1-5]";
              theme_end = [
                38
                75
              ];
              target = 51;
              skip = [
                "S05E02"
                "S05E26"
              ];
            }
          ];
          description = "Series whose later split parts get the opening theme prepended.";
        };
        gotifyUrl = lib.mkOption {
          type = lib.types.nullOr lib.types.str;
          default =
            if config.services.gotify.enable then
              "http://${gotifyEnv.GOTIFY_SERVER_LISTENADDR}:${toString gotifyEnv.GOTIFY_SERVER_PORT}"
            else
              null;
          description = "Gotify server for approval requests, failures and the daily digest.";
        };
      };

      config = lib.mkIf config.my.host.services.mediaHealth (
        import ./_media-health.nix (args // { inherit cfg inputs; })
      );
    };
}
