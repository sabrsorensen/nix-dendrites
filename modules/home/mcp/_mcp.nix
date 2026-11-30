{ lib, pkgs, ... }:
{
  programs.mcp = {
    enable = true;
    servers = {
      Context7 = lib.mkDefault {
        url = "https://mcp.context7.com/mcp";
        headers.CONTEXT7_API_KEY = "{env:CONTEXT7_API_KEY}";
      };
      # The packaged binary, not `nix run github:utensils/mcp-nixos`: building on first
      # start outlasted Claude Code's 30 s MCP connection timeout.
      NixOS = {
        command = lib.getExe pkgs.mcp-nixos;
        startup_timeout_sec = 300;
      };
    };
  };
}
