{ inputs }:
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.my.pi.ollama;
  tunnel = cfg.tunnel;
  # Merged into settings.json rather than owning it: Pi writes that file itself
  # (lastChangelogVersion, Ctrl+S thinking level). Managed keys win on activation.
  managedSettings = pkgs.writeText "pi-managed-settings.json" (
    builtins.toJSON {
      # CPU prompt processing of 20k+ uncached tokens outlasts the 5 min default.
      httpIdleTimeoutMs = 1200000;
      modelThinkingLevels = lib.genAttrs (map (id: "ollama/${id}") cfg.models) (_: cfg.thinkingLevel);
    }
  );

  piPackage = inputs.llm-agents.packages.${pkgs.stdenv.hostPlatform.system}.pi;
in
{
  config = lib.mkIf config.my.features.pi {
    home.packages = [ piPackage ];

    # Appended after Pi's built-in prompt; tuned for small local models.
    # Read-only once deployed: edit ./APPEND_SYSTEM.md here, then /reload in Pi.
    home.file.".pi/agent/APPEND_SYSTEM.md".source = ./APPEND_SYSTEM.md;

    home.activation.piSettings = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
      settings="$HOME/.pi/agent/settings.json"
      run mkdir -p "$HOME/.pi/agent"
      if [ -s "$settings" ] && ${pkgs.jq}/bin/jq -e . "$settings" >/dev/null 2>&1; then
        merged="$(${pkgs.jq}/bin/jq -s '.[0] * .[1]' "$settings" ${managedSettings})"
      else
        merged="$(cat ${managedSettings})"
      fi
      if [ -z "''${DRY_RUN:-}" ]; then
        printf '%s\n' "$merged" > "$settings.tmp" && mv "$settings.tmp" "$settings"
      fi
    '';

    my.pi.ollama.baseUrl = lib.mkIf (tunnel.sshHost != null) (
      lib.mkDefault "http://127.0.0.1:${toString tunnel.localPort}/v1"
    );

    # Keeps the remote Ollama on this machine's localhost. Needs a key that
    # works without an agent (BatchMode); retries while the host is away.
    systemd.user.services.ollama-tunnel = lib.mkIf (tunnel.sshHost != null) {
      Unit.Description = "SSH tunnel to Ollama on ${tunnel.sshHost}";
      Service = {
        ExecStart = lib.escapeShellArgs [
          "${pkgs.openssh}/bin/ssh"
          "-N"
          "-o"
          "BatchMode=yes"
          "-o"
          "ExitOnForwardFailure=yes"
          "-o"
          "ForwardAgent=no"
          "-o"
          "ServerAliveInterval=30"
          "-o"
          "ServerAliveCountMax=3"
          "-L"
          "127.0.0.1:${toString tunnel.localPort}:127.0.0.1:${toString tunnel.remotePort}"
          tunnel.sshHost
        ];
        Restart = "always";
        RestartSec = 15;
      };
      Install.WantedBy = [ "default.target" ];
    };

    home.file.".pi/agent/models.json" = lib.mkIf (cfg.models != [ ]) {
      text = builtins.toJSON {
        "$schema" = "https://pi.dev/schemas/models.schema.json";
        providers.ollama = {
          inherit (cfg) baseUrl;
          api = "openai-completions";
          # Ollama ignores the key; Pi only lists a provider that has one.
          apiKey = "ollama";
          models = map (id: {
            inherit id;
            inherit (cfg) contextWindow reasoning input;
          }) cfg.models;
        };
      };
    };
  };
}
