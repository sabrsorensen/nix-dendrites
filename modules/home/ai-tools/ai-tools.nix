{ inputs, ... }:
let
  homeModule = import ./_ai-tools.nix { inherit inputs; };
in
{
  flake-file.inputs = {
    # The npm release, not the GitHub source: since 2.x the repo's .claude-plugin/plugin.json
    # starts ${CLAUDE_PLUGIN_ROOT}/start.mjs, an uncommitted build artifact, so Claude Code's MCP
    # server failed to start. The npm tarball is self-consistent (plugin.json starts the shipped
    # server.mjs) and also carries .codex-plugin/.
    context-mode = {
      url = "https://registry.npmjs.org/context-mode/-/context-mode-2.2.4.tgz";
      flake = false;
    };
    superpowers = {
      url = "github:obra/superpowers";
      flake = false;
    };
    ponytail = {
      url = "github:DietrichGebert/ponytail";
      flake = false;
    };
  };

  dendritic.homeManagerModules = [ homeModule ];
  flake.modules.homeManager.ai-tools = homeModule;

  flake.modules.nixos.ai-tools =
    { config, lib, ... }:
    lib.mkIf (config.my.host.features.claudeCode || config.my.host.features.codex) {
      # Home Manager uses the global pkgs, and rtk is licensed asl20 + bsl11.
      my.unfreePackageNames = [ "rtk" ];
    };
}
