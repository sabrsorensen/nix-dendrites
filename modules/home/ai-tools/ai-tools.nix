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
    # Update these revisions together using the nixpkgs pin in llm-agents' lock.
    # Its package catalog needs that toolchain and its binary cache uses that pin.
    llm-agents = {
      url = "github:numtide/llm-agents.nix/461dff56ddbc1b0bce660a80638014beabf05722";
      inputs.nixpkgs.follows = "llm-agents-nixpkgs";
    };
    llm-agents-nixpkgs.url = "github:NixOS/nixpkgs/0239e8531fa85b5e6c75eb4bac462c20a9aae230";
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
