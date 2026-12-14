{ inputs, ... }:
let
  module =
    args@{
      config,
      lib,
      pkgs,
      ...
    }:
    let
      isSteamDeck = config.my.host.platform == "steamdeck";
      jovianPipewireBroken = "1.6.12-jupiter0-jovian1";
    in
    {
      # Jovian's option surface is imported on every host so broadcast
      # steamdeck modules can set `jovian.*` under their own gates. Almost all
      # of Jovian is behind its own enable options; the two exceptions are
      # neutralised here so non-Deck hosts get none of its behaviour:
      #   - modules/jovian/overlay.nix adds Jovian's package overlay
      #     (gamescope, mangohud, steam, ...) unconditionally, which silently
      #     replaced those packages -- and cache hits for everything built on
      #     them, e.g. Bottles -- on every desktop. Disabled and re-added only
      #     for the steamdeck platform.
      #   - modules/jovian/workarounds.nix defaults ignoreMissingKernelModules
      #     to true, making makeModulesClosure tolerate missing initrd kernel
      #     modules on every host. Default it on only for the Deck.
      imports = [ inputs.jovian-nixos.nixosModules.default ];
      disabledModules = [ "${inputs.jovian-nixos}/modules/jovian/overlay.nix" ];
      config = lib.mkMerge [
        { jovian.workarounds.ignoreMissingKernelModules = lib.mkDefault isSteamDeck; }
        (lib.mkIf isSteamDeck (
          lib.mkMerge [
            {
              nixpkgs.overlays = [
                inputs.jovian-nixos.overlays.default
                # Jovian-NixOS#613: Jovian's pipewire fork keeps nixpkgs'
                # patches, but its source already carries the upstream
                # libcamera 0.8 fix, so nixpkgs' libcamera-0.8-compat.patch
                # fails to apply. Pinned to the exact fork version so a Jovian
                # bump drops this and fails loud if it's still needed.
                # services.pipewire.package is jovianPackages.pipewire, so
                # override it inside Jovian's scope.
                (_: prev: {
                  jovianPackages = prev.jovianPackages.overrideScope (
                    _: sprev: {
                      pipewire =
                        if sprev.pipewire.version == jovianPipewireBroken then
                          sprev.pipewire.overrideAttrs (old: {
                            patches = builtins.filter (p: !lib.hasSuffix "libcamera-0.8-compat.patch" (toString p)) (
                              old.patches or [ ]
                            );
                          })
                        else
                          sprev.pipewire;
                    }
                  );
                })
              ];
              warnings = lib.optional (pkgs.jovianPackages.pipewire.version == jovianPipewireBroken) ''
                pipewire ${jovianPipewireBroken} is built without nixpkgs'
                libcamera-0.8-compat.patch (Jovian-NixOS#613; the fork already has
                the fix). Drop the overlay in
                modules/platforms/steamdeck/_steamdeck/jovian/jovian.nix once the
                issue is closed -- check with:
                  gh issue view 613 -R Jovian-Experiments/Jovian-NixOS --json state
              '';
            }
            (import ./_jovian.nix args)
          ]
        ))
      ];
    };
in
module
