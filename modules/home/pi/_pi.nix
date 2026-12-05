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

  # Pi runs every tool call with this user's rights and no approval step, and
  # this user is in docker/wheel and a Nix trusted user (root-equivalent paths).
  # bwrap leaves it the git checkout (or cwd), ~/.pi and a read-only system,
  # with an empty /run (no docker/podman sockets, SSH agent, D-Bus, sops
  # secrets), no rest of $HOME, no /nix/var (no Nix daemon), and no_new_privs
  # (sudo and other setuid wrappers can't elevate). Network is shared so it can
  # reach Ollama on localhost.
  piSandboxed = pkgs.writeShellApplication {
    name = "pi";
    runtimeInputs = [
      pkgs.bubblewrap
      pkgs.git
    ];
    text = ''
      work="$(git rev-parse --show-toplevel 2>/dev/null || pwd -P)"
      case "$work" in
        / | "$HOME")
          echo "pi: refusing to sandbox $work (it would expose all of it); cd into a project" >&2
          exit 1
          ;;
      esac
      mkdir -p "$HOME/.pi"
      args=(
        --die-with-parent
        --unshare-all
        --share-net
        --ro-bind /nix/store /nix/store
        --ro-bind /etc /etc
        --ro-bind /bin /bin
        --ro-bind /usr /usr
        --proc /proc
        --dev /dev
        --tmpfs /tmp
        --tmpfs /run
        --ro-bind /run/current-system /run/current-system
        --tmpfs "$HOME"
        --bind "$HOME/.pi" "$HOME/.pi"
        --bind "$work" "$work"
        --chdir "$PWD"
        --setenv XDG_RUNTIME_DIR /tmp
        --unsetenv SSH_AUTH_SOCK
        --unsetenv DBUS_SESSION_BUS_ADDRESS
      )
      # Git identity for commits; nothing secret lives in these.
      for f in .gitconfig .config/git; do
        if [ -e "$HOME/$f" ]; then
          args+=(--ro-bind "$HOME/$f" "$HOME/$f")
        fi
      done
      exec bwrap "''${args[@]}" -- ${lib.getExe piPackage} "$@"
    '';
  };

  # Explicit escape hatch, never on the model's side of the sandbox.
  piUnsandboxed = pkgs.writeShellScriptBin "pi-unsandboxed" ''
    exec ${lib.getExe piPackage} "$@"
  '';
in
{
  config = lib.mkIf config.my.features.pi {
    home.packages =
      if config.my.pi.sandbox then
        [
          piSandboxed
          piUnsandboxed
        ]
      else
        [ piPackage ];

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
