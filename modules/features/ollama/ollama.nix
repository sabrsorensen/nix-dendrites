{ ... }:
{
  flake.modules.nixos.ollama =
    args@{
      config,
      lib,
      pkgs,
      ...
    }:
    {
      options.my.host.features.ollama = lib.mkEnableOption "Ollama local LLM runtime";
      config = lib.mkIf config.my.host.features.ollama (import ./_ollama.nix args);
    };
}
