{ inputs, ... }:
let
  homeModule = import ./_codex.nix { inherit inputs; };
in
{
  # The package comes from llm-agents (declared in ai-tools.nix).
  dendritic.homeManagerModules = [ homeModule ];
  flake.modules.homeManager.codex = homeModule;

  flake.modules.nixos.codex =
    { lib, ... }:
    {
      options.my.host.features.codex = lib.mkEnableOption "Codex CLI";
    };
}
