{ inputs, lib, ... }:
let
  # Options are declared always so the managed-user boundary (_home.nix) can
  # set them before bootstrap; the implementation waits for the input.
  optionModule =
    { lib, ... }:
    {
      options.my.features.pi = lib.mkEnableOption "the Pi coding agent";
      options.my.pi.sandbox = lib.mkOption {
        type = lib.types.bool;
        default = true;
        description = ''
          Run `pi` inside bubblewrap (see _pi.nix). `pi-unsandboxed` stays
          available for deliberate unsandboxed runs.
        '';
      };
      options.my.pi.ollama = {
        baseUrl = lib.mkOption {
          type = lib.types.str;
          default = "http://127.0.0.1:11434/v1";
          description = "OpenAI-compatible endpoint of the Ollama server Pi talks to.";
        };
        models = lib.mkOption {
          type = lib.types.listOf lib.types.str;
          default = [ ];
          description = "Ollama model tags offered to Pi; empty leaves models.json unmanaged.";
        };
        thinkingLevel = lib.mkOption {
          type = lib.types.enum [
            "off"
            "minimal"
            "low"
            "medium"
            "high"
          ];
          default = "low";
          description = "Startup thinking level for these models; CPU output is ~10 tokens/s.";
        };
        contextWindow = lib.mkOption {
          type = lib.types.ints.positive;
          default = 65536;
          description = "Context window Pi assumes; keep it at Ollama's OLLAMA_CONTEXT_LENGTH.";
        };
        reasoning = lib.mkOption {
          type = lib.types.bool;
          default = true;
          description = "Whether the models support thinking, so Pi offers thinking levels.";
        };
        input = lib.mkOption {
          type = lib.types.listOf (
            lib.types.enum [
              "text"
              "image"
            ]
          );
          default = [
            "text"
            "image"
          ];
          description = "Input types the models accept; Pi only sends images to vision models.";
        };
        tunnel = {
          sshHost = lib.mkOption {
            type = lib.types.nullOr lib.types.str;
            default = null;
            description = ''
              SSH destination (an ~/.ssh/config alias) running Ollama on its
              localhost. When set, a user service forwards it to baseUrl's port.
            '';
          };
          localPort = lib.mkOption {
            type = lib.types.port;
            default = 11434;
          };
          remotePort = lib.mkOption {
            type = lib.types.port;
            default = 11434;
          };
        };
      };
    };
  piModule = import ./_pi.nix { inherit inputs; };
  homeModules = [ optionModule ] ++ lib.optional (inputs ? llm-agents) piModule;
in
{
  # The llm-agents input and its binary cache are declared in ai-tools.nix.
  dendritic.homeManagerModules = homeModules;
  flake.modules.homeManager.pi.imports = homeModules;

  flake.modules.nixos.pi =
    { config, lib, ... }:
    let
      host = config.my.host;
      ollama = config.services.ollama;
      server = config.my.pi.ollamaServer;
      remote =
        if server != null && !ollama.enable then inputs.self.nixosConfigurations.${server}.config else null;
    in
    {
      options.my.host.features.pi = lib.mkEnableOption "the Pi coding agent";
      options.my.pi.ollamaServer = lib.mkOption {
        type = lib.types.nullOr lib.types.str;
        default = null;
        example = "atlasuponraiden";
        description = ''
          nixosConfigurations output whose Ollama Pi uses when this host runs
          none. Reached over an SSH tunnel to its my.host.name ~/.ssh/config
          alias (e.g. AtlasUponRaiden), since Ollama has no authentication and
          stays on localhost.
        '';
      };

      config = lib.mkIf host.features.pi {
        assertions = lib.optional (remote != null) {
          assertion = remote.services.ollama.enable;
          message = "my.pi.ollamaServer = \"${server}\", but that host does not enable Ollama.";
        };

        # Point Pi at this host's own Ollama when it runs one, otherwise at
        # the remote server through a localhost SSH tunnel.
        home-manager.users.${host.home.username}.my.pi.ollama = lib.mkIf host.home.enable (
          if ollama.enable then
            {
              baseUrl = "http://${ollama.host}:${toString ollama.port}/v1";
              models = ollama.loadModels;
              contextWindow = lib.toInt ollama.environmentVariables.OLLAMA_CONTEXT_LENGTH;
            }
          else if remote != null then
            {
              models = remote.services.ollama.loadModels;
              contextWindow = lib.toInt remote.services.ollama.environmentVariables.OLLAMA_CONTEXT_LENGTH;
              tunnel = {
                # The home ssh module's per-host alias, with its own key.
                sshHost = remote.my.host.name;
                remotePort = remote.services.ollama.port;
              };
            }
          else
            { }
        );
      };
    };
}
