{ inputs }:
{
  config,
  lib,
  pkgs,
  ...
}:
let
  codexPackage = inputs.llm-agents.packages.${pkgs.stdenv.hostPlatform.system}.codex;
in
{
  options.my.features.codex = lib.mkEnableOption "Codex CLI";
  config = lib.mkIf config.my.features.codex {
    programs.codex = lib.mkMerge [
      # mkDefault so this composes with the richer wsl-work-home Codex
      # profile (programs.codex with MCP servers) without conflicting when
      # both features are enabled on the same host.
      (lib.mkDefault {
        enable = true;
        package = codexPackage;
      })
      {
        # codex >= 0.157 auto-starts a background app-server daemon, which
        # refuses to install unless it finds the official "complete package"
        # layout (codex-package.json beside bin/). codex-nix shipped the bare
        # release binary, so every launch failed with "this CLI has no complete
        # local package" (openai/codex#48050). llm-agents ships that layout,
        # but the daemon is untested here: keep the 0.156 default until it is.
        settings.features.daemon_auto_start = false;
        plugins = [
          inputs.context-mode
          # Superpowers agentic-skills framework (github:obra/superpowers).
          # The repo ships a .codex-plugin/plugin.json manifest, so Codex
          # loads its skills straight from the plugin source.
          inputs.superpowers
          # Ponytail "lazy senior dev" mode (github:DietrichGebert/ponytail),
          # via its .codex-plugin/plugin.json. Its two lifecycle hooks must be
          # trusted once in Codex's /hooks before they run.
          inputs.ponytail
        ];
      }
    ];

    warnings = [
      ''
        programs.codex sets features.daemon_auto_start = false because the
        old codex-nix binary lacked the complete-package layout the 0.157
        daemon installer requires (openai/codex#48050). The llm-agents codex
        now ships codex-package.json, so this is likely unneeded: remove the
        override from modules/home/codex/_codex.nix once
        `codex --enable daemon_auto_start` starts normally.
      ''
    ];

    # The ponytail plugin's hooks invoke a bare `node`.
    home.packages = [ pkgs.nodejs ];
  };
}
