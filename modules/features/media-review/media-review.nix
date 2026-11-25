{
  flake.modules.nixos.media-review =
    args@{
      config,
      lib,
      pkgs,
      ...
    }:
    {
      options.my.host.features.mediaReview =
        lib.mkEnableOption "media-review GUI for AtlasUponRaiden's media-health (splits, approvals, problems)";

      config = lib.mkIf config.my.host.features.mediaReview (import ./_media-review.nix args);
    };
}
