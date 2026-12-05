{ inputs, ... }:
{
  # Codex and herdr come from the llm-agents input, declared in
  # modules/home/ai-tools/ai-tools.nix; this profile only consumes it.
  imports = [ (import ./_codex.nix { inherit inputs; }) ];
}
