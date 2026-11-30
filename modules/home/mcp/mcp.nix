{ inputs, ... }:
let
  commonModule = import ./_mcp.nix;
  workModule = import ./_mcp-work.nix;
  homeModule =
    {
      config,
      lib,
      pkgs,
      ...
    }:
    {
      options.my.features = {
        mcpCommon = lib.mkEnableOption "common MCP clients";
        workMcp = lib.mkEnableOption "work MCP clients";
      };
      config = lib.mkMerge [
        (lib.mkIf config.my.features.mcpCommon (commonModule {
          inherit lib pkgs;
        }))
        (lib.mkIf config.my.features.workMcp (workModule { }))
      ];
    };
in
{
  dendritic.homeManagerModules = [ homeModule ];
  flake.modules.homeManager.mcp = homeModule;

  flake.modules.nixos.mcp =
    { lib, ... }:
    {
      options.my.host.features = {
        mcpCommon = lib.mkEnableOption "common MCP client profile";
      };
    };
}
