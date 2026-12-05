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
    # codex, rtk, herdr and pi packages. No nixpkgs follows: upstream's binary
    # cache only hits on its own nixpkgs (and its unfree config applies there).
    llm-agents.url = "github:numtide/llm-agents.nix";
  };

  dendritic.homeManagerModules = [ homeModule ];
  flake.modules.homeManager.ai-tools = homeModule;

  flake.modules.nixos.ai-tools =
    { config, lib, ... }:
    let
      features = config.my.host.features;
    in
    lib.mkIf (features.claudeCode || features.codex || features.pi) {
      nix.settings = {
        extra-substituters = [ "https://cache.numtide.com" ];
        extra-trusted-public-keys = [
          "niks3.numtide.com-1:DTx8wZduET09hRmMtKdQDxNNthLQETkc/yaX7M4qK0g="
        ];
      };
    };
}
