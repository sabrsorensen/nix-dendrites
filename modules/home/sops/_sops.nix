{
  homeDirectory,
  inputs,
  isManagedPersonal,
  lib,
  pkgs,
  ...
}:
{
  home.sessionVariables.SOPS_AGE_KEY_CMD = "${pkgs.ssh-to-age}/bin/ssh-to-age -private-key < ${homeDirectory}/.ssh/sops_ed25519";

  sops = {
    age.sshKeyPaths = lib.mkForce [ "${homeDirectory}/.ssh/sops_ed25519" ];
  }
  // lib.optionalAttrs isManagedPersonal {
    defaultSopsFile = "${inputs.nix-secrets}/secrets.yaml";
    secrets = {
      arr_mcp_token = { };
      context7_api_key = { };
      github_nixos_mcp_token = { };
    };
  };
}
