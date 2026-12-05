{ lib, pkgs, ... }:
let
  # qwen4 needs Ollama >= 0.40.21; nixpkgs has 0.40.15 (master: 0.40.19).
  # The llama.cpp pin must match the release's LLAMA_CPP_VERSION file.
  ollamaVersion = "0.40.21";
  llamaCppVersion = "b12973";
  ollama = pkgs.ollama.overrideAttrs (old: {
    version = ollamaVersion;
    src = pkgs.fetchFromGitHub {
      owner = "ollama";
      repo = "ollama";
      tag = "v${ollamaVersion}";
      hash = "sha256-Xz5NVnrMuJIWb5iMhsDB/66d2V4rzuiRJUI7nxVaznk=";
    };
    vendorHash = "sha256-uve9hwFUf+AJC05tu8R5jii6llDGyEe3ZCxnnvede78=";
    passthru = old.passthru // {
      inherit llamaCppVersion;
      llamaCppSrc = pkgs.fetchFromGitHub {
        owner = "ggml-org";
        repo = "llama.cpp";
        tag = llamaCppVersion;
        hash = "sha256-sgTY3x8G5wCiMdUd33k+OYpYAS4Z6Z3jnHBx0GTHZrc=";
      };
    };
  });
in
{
  warnings = lib.optional (lib.versionOlder pkgs.ollama.version ollamaVersion) ''
    ollama: overriding nixpkgs ${pkgs.ollama.version} with ${ollamaVersion} (llama.cpp
    ${llamaCppVersion}) because qwen4 needs >= ${ollamaVersion}. This stops printing once
    nixpkgs catches up; then remove the override in modules/features/ollama/_ollama.nix.
    Check with:
      nix eval --raw .#nixosConfigurations.atlasuponraiden.pkgs.ollama.version
  '';

  # CPU inference by default; a host with a supported GPU sets
  # services.ollama.package (e.g. pkgs.ollama-cuda) in its own config.
  # Listens on localhost only -- expose it deliberately per host if needed.
  services.ollama = {
    enable = true;
    package = lib.mkDefault (
      if lib.versionOlder pkgs.ollama.version ollamaVersion then ollama else pkgs.ollama
    );
    host = lib.mkDefault "127.0.0.1";
    loadModels = [
      # MoE tags (~3-4B active params) so they stay fast on CPU; bare
      # "gemma4" is the small e4b model.
      "qwen4:35b-a3b"
      "gemma4:26b"
    ];
    environmentVariables = {
      # Ollama's 4k default context (without a big GPU) truncates an agent's
      # system prompt and tool output; the pi feature reads this value back.
      # 32k left Pi compacting constantly (it reserves 16k and keeps 20k).
      OLLAMA_CONTEXT_LENGTH = lib.mkDefault "65536";
      # Reloading a 36 GB model after the default 5 idle minutes costs ~1 min.
      OLLAMA_KEEP_ALIVE = lib.mkDefault "30m";
    };
  };
}
