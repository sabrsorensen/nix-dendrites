{ ... }:
{
  # Deployment is deliberately a normal broadcast module: host declarations
  # provide only facts and this module derives the operational policy.
  flake.modules.nixos.deployment =
    args@{
      config,
      inputs,
      lib,
      pkgs,
      ...
    }:
    let
      cfg = config.my.deployment;
      hasHashedPasswordSecret = config ? sops && config.sops.secrets ? hashed_password;
      enableRemoteUser = cfg.enableRemoteUser && hasHashedPasswordSecret;
      isAtlas = config.my.host.name == "AtlasUponRaiden";
      isWsl = config.my.host.platform == "wsl";
      atlasBuilder = {
        hostName = "AtlasUponRaiden";
        protocol = "ssh-ng";
        sshUser = "nix-remote";
        sshKey = "/root/.ssh/nix_atlasuponraiden_id_ed25519";
        systems = [
          "x86_64-linux"
          "aarch64-linux"
          "i686-linux"
        ];
        maxJobs = 4;
        speedFactor = 200;
        supportedFeatures = [
          "benchmark"
          "big-parallel"
          "kvm"
          "nixos-test"
        ];
      };
      # Unrestricted on purpose. Deploying a system closure is root, and nix-remote is a trusted
      # user, so it can always get root (e.g. via a store path it adds itself); a command allowlist
      # only broke deploys whenever nh changed how it activates. The boundary is the SSH key:
      # anything in authorizedKeyFiles is root on this host.
      remoteDeployRule = {
        users = [ "nix-remote" ];
        commands = [
          {
            command = "ALL";
            options = [ "NOPASSWD" ];
          }
        ];
      };
    in
    {
      config = import ./_deployment.nix (
        args
        // {
          inherit
            cfg
            enableRemoteUser
            isAtlas
            isWsl
            atlasBuilder
            remoteDeployRule
            ;
        }
      );
    };
}
