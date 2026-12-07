{ inputs }:
let
  homeModule =
    {
      config,
      lib,
      pkgs,
      ...
    }:
    let
      codexPackage = inputs.llm-agents.packages.${pkgs.stdenv.hostPlatform.system}.codex;
      username = config.home.username;
      homeDirectory = config.home.homeDirectory;
      secretExports =
        lib.concatMapStringsSep "\n"
          (spec: ''
            if [ -r ${lib.escapeShellArg spec.path} ]; then
              export ${spec.env}="$(cat ${lib.escapeShellArg spec.path})"
            fi
          '')
          [
            {
              env = "GITHUB_NIXOS_MCP_TOKEN";
              path = config.sops.secrets.github_nixos_mcp_token.path;
            }
            {
              env = "HIGISH_GITHUB_NIXOS_MCP_TOKEN";
              path = config.sops.secrets.higish_github_nixos_mcp_token.path;
            }
            {
              env = "PULUMI_NIXOS_MCP_TOKEN";
              path = config.sops.secrets.pulumi_nixos_mcp_token.path;
            }
            {
              env = "CONTEXT7_API_KEY";
              path = config.sops.secrets.context7_api_key.path;
            }
            {
              env = "POSTMAN_API_KEY";
              path = config.sops.secrets.postman_nixos_mcp_token.path;
            }
            {
              env = "PERSONAL_ACCESS_TOKEN";
              path = config.sops.secrets.azdo_nixos_mcp_token.path;
            }
            {
              env = "SNYK_TOKEN";
              path = config.sops.secrets.snyk_nixos_mcp_token.path;
            }
          ];
      wrappedCodex = pkgs.symlinkJoin {
        name = "codex-wrapped-${lib.getVersion codexPackage}";
        paths = [ codexPackage ];
        nativeBuildInputs = [ pkgs.makeWrapper ];
        postBuild = ''
          wrapProgram "$out/bin/codex" --run ${lib.escapeShellArg secretExports}
        '';
      };
      herdrPackage = inputs.llm-agents.packages.${pkgs.stdenv.hostPlatform.system}.herdr;
      # The skill doc is authoritative from the herdr binary itself (`herdr
      # --skill`), so it's generated at build time instead of hand-copied —
      # it can't drift from the pinned herdr version.
      herdrSkill = pkgs.runCommand "herdr-skill.md" { nativeBuildInputs = [ herdrPackage ]; } ''
        herdr --skill > "$out"
      '';
      codexConfig = "${homeDirectory}/.codex/config.toml";
      azdoMcpLibraryPath = lib.makeLibraryPath (
        with pkgs;
        [
          libsecret
          glib
          libgcrypt
          pcre2
          util-linux
          libselinux
          libffi
          libgpg-error
        ]
      );
      azdoMcp = pkgs.writeShellApplication {
        name = "azdo-mcp";
        runtimeInputs = [ pkgs.nodejs ];
        text = ''
          export LD_LIBRARY_PATH=${lib.escapeShellArg azdoMcpLibraryPath}''${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
          exec ${pkgs.nodejs}/bin/npx "$@"
        '';
      };
    in
    {
      options.my.features.wslCodex = lib.mkEnableOption "WSL work Codex profile";
      config = lib.mkIf config.my.features.wslCodex {
        home.packages = [
          pkgs.bubblewrap
          (pkgs.python3.withPackages (ps: [ ps.pyyaml ]))
          azdoMcp
        ]
        ++ lib.optional (pkgs ? spec-kit) pkgs.spec-kit;
        home.file.".codex/AGENTS.md".text = ''
          # Higi engineering tool routing

          For Higi work, honor explicit tool requests and saved github-access
          or atlassian-access preferences. Otherwise, prefer authenticated GitHub
          CLI (gh) for GitHub and authenticated Atlassian TWG CLI (twg) for Jira
          and Confluence.

          If the preferred CLI is unavailable or unauthenticated, use HigishGitHub
          for higish repositories, HigiJira for Jira, and HigiConfluence for
          Confluence. Obtain any required Atlassian cloud ID from the same
          connector that will use it.
        '';
        home.file.".codex/skills/herdr/SKILL.md" = {
          source = herdrSkill;
          force = true;
        };
        # Context Mode's hooks are supplied by the Codex plugin, so they must
        # not be copied into hooks.json (which Herdr owns).  Context Mode v2
        # dropped its companion AGENTS.md (configs/codex/AGENTS.md): routing is
        # done by the plugin's hooks, and setup never touches instruction files.
        # Home Manager normally links this file from the Nix store.  Herdr's
        # Codex integration must update it to enable hooks, so the activation
        # bridge below turns the generated link into a mutable user file after
        # each generation has been linked.
        home.activation.herdrCodexPrepareConfig = lib.hm.dag.entryBefore [ "checkLinkTargets" ] ''
          if [ -f ${lib.escapeShellArg codexConfig} ] && [ ! -L ${lib.escapeShellArg codexConfig} ]; then
            run mv -f ${lib.escapeShellArg codexConfig} ${lib.escapeShellArg "${codexConfig}.herdr-previous"}
          fi
        '';
        home.activation.herdrCodexIntegration = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
          codex_home=${lib.escapeShellArg homeDirectory}/.codex
          run mkdir -p "$codex_home"
          if [ -L ${lib.escapeShellArg codexConfig} ]; then
            run cp --remove-destination "$(readlink -f ${lib.escapeShellArg codexConfig})" ${lib.escapeShellArg codexConfig}
          fi
          run ${lib.getExe herdrPackage} integration install codex
        '';
        programs.codex = {
          enable = true;
          package = wrappedCodex;
          enableMcpIntegration = true;
          settings = {
            features.hooks = true;
            # Context Mode ships its MCP server, skills, and hook definitions
            # as a Codex plugin. Plugin hooks remain feature-gated upstream.
            features.plugin_hooks = true;
            model = "gpt-6-sol";
            model_reasoning_effort = "medium";
            notice.model_migrations = {
              "gpt-5.3-codex" = "gpt-5.5";
              "gpt-5.4" = "gpt-5.5";
            };
            personality = "pragmatic";
            skills.config = [
              {
                path = "${homeDirectory}/.codex/skills/herdr/SKILL.md";
                enabled = true;
              }
            ];
            projects = {
              "${homeDirectory}/src/nix-dendrites".trust_level = "trusted";
            };
            tui = {
              model_availability_nux."gpt-6-astra" = 2;
              screen_reader_detection_done = true;
            };
            mcp_servers = {
              Azure = {
                command = "npx";
                args = [
                  "-y"
                  "@azure/mcp@latest"
                  "server"
                  "start"
                ];
                startup_timeout_sec = 600;
              };
              AZDOLocal = {
                command = "${azdoMcp}/bin/azdo-mcp";
                args = [
                  "-y"
                  "@azure-devops/mcp@next"
                  "higicore"
                  "--authentication"
                  "pat"
                ];
                env_vars = [ "PERSONAL_ACCESS_TOKEN" ];
                startup_timeout_sec = 600;
              };
              Context7 = {
                url = "https://mcp.context7.com/mcp";
                env_http_headers.CONTEXT7_API_KEY = "CONTEXT7_API_KEY";
              };
              GitHub = {
                url = "https://api.githubcopilot.com/mcp";
                bearer_token_env_var = "GITHUB_NIXOS_MCP_TOKEN";
              };
              HigishGitHub = {
                url = "https://api.githubcopilot.com/mcp";
                bearer_token_env_var = "HIGISH_GITHUB_NIXOS_MCP_TOKEN";
              };
              HigiConfluence.url = "https://mcp.atlassian.com/v2/mcp";
              HigiJira.url = "https://mcp.atlassian.com/v2/mcp";
              #Pulumi = {
              #  url = "https://mcp.ai.pulumi.com/mcp";
              #  bearer_token_env_var = "PULUMI_NIXOS_MCP_TOKEN";
              #};
              #Postman = {
              #  command = "npx";
              #  args = [
              #    "@postman/postman-mcp-server"
              #    "--full"
              #    "--region"
              #    "us"
              #  ];
              #  env_vars = [ "POSTMAN_API_KEY" ];
              #};
              #Snyk = {
              #  command = "npx";
              #  args = [
              #    "-y"
              #    "snyk@latest"
              #    "mcp"
              #    "-t"
              #    "stdio"
              #  ];
              #  env_vars = [ "SNYK_TOKEN" ];
              #  startup_timeout_sec = 300;
              #};
            };
            hooks.state = {
              "${homeDirectory}/.codex/hooks.json:session_start:0:0" = {
                trusted_hash = "sha256:219a76f1453ea3d5eaa859c97679f86f7faf3d8669db007cb16e071381f1d573";
              };
              "context-mode@home-manager:.codex-plugin/hooks.json:post_tool_use:0:0".trusted_hash =
                "sha256:0d237345f8d46110d36cd0ef08e79b55fa151a07691dee36d492aa6f64bc0efd";
              "context-mode@home-manager:.codex-plugin/hooks.json:pre_compact:0:0".trusted_hash =
                "sha256:ac1f9e5eb71ca262492150381d8f078b897056fc691f9973fc56d7b1b402e648";
              "context-mode@home-manager:.codex-plugin/hooks.json:pre_tool_use:0:0".trusted_hash =
                "sha256:56da0c4249dc7af048f42ae458fb83931926a8af41ec6fab5ae819ff3a8c83ae";
              "context-mode@home-manager:.codex-plugin/hooks.json:session_start:0:0".trusted_hash =
                "sha256:a6cc6a322d0931bdd68a5969e523cd71e6eedccab4850e8996c8948311173618";
              "context-mode@home-manager:.codex-plugin/hooks.json:stop:0:0".trusted_hash =
                "sha256:9205c1763e40c0256ab334e2e96c037c1cdf5b8bfaddba31ed19d93d3388586a";
              "context-mode@home-manager:.codex-plugin/hooks.json:user_prompt_submit:0:0".trusted_hash =
                "sha256:114549c484c131b94782d3424527dd1042d48bc3a8616a11299acdf60b112572";
            };
          };
        };
      };
    };
in
{
  dendritic.homeManagerModules = [ homeModule ];
  flake.modules.homeManager.wsl-codex = homeModule;
}
