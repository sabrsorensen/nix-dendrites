{ ... }:
{
  flake.modules.nixos.arr-mcp =
    args@{ config, lib, ... }:
    let
      cfg = config.my.arrMcp;
      serviceName = "arr-mcp";
      containerUid = 2202;
      containerGid = 2202;
      localAddr = "127.0.0.1:6060";
    in
    {
      options.my.arrMcp = {
        hostName = lib.mkOption {
          type = lib.types.str;
          default = serviceName;
          description = "Local hostname published for arr-mcp.";
        };
        dataDir = lib.mkOption {
          type = lib.types.str;
          default = "/opt/arr-mcp/config";
          description = "Host directory mounted as arr-mcp's /config (config.yaml, audit and session databases).";
        };
      };

      options.my.host.services.arrMcp = lib.mkEnableOption "arr-mcp MCP server for the *arr stack";
      config = lib.mkIf config.my.host.services.arrMcp (
        import ./_arr-mcp.nix (
          args
          // {
            inherit
              cfg
              containerGid
              containerUid
              localAddr
              serviceName
              ;
          }
        )
      );
    };
}
