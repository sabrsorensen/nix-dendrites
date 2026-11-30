{
  inputs,
  isGui,
  isWsl,
  lib,
  pkgs,
  secretRoot ? inputs.nix-secrets,
  ...
}:
let
  gpgKeysDir = "${secretRoot}/gpg-keys";
  ascFiles = builtins.filter (name: lib.hasSuffix ".asc" name) (
    builtins.attrNames (builtins.readDir gpgKeysDir)
  );
in
{
  home.packages = lib.optional isGui pkgs.kdePackages.kleopatra;

  # At boot, hm-activate-<user> runs importGpgKeys before the user has logged
  # in, so /run/user/<uid> does not exist yet and the keyboxd/gpg-agent that
  # gpg spawns put their sockets in ~/.gnupg instead. They outlive activation,
  # and once the session starts every gpg looks in /run/user/<uid>/gnupg,
  # starts a second keyboxd, and that one waits forever on the
  # public-keys.d/pubring.db lock the orphan holds ("database_open ... waiting
  # for lock"), so commit signing times out. Stop them when they were started
  # with the fallback socket dir; a normal in-session switch is left alone.
  home.activation.stopActivationGpgDaemons = lib.hm.dag.entryAfter [ "importGpgKeys" ] ''
    export GNUPGHOME="$HOME/.gnupg"
    if [[ "$(${pkgs.gnupg}/bin/gpgconf --list-dirs socketdir)" == "$GNUPGHOME" ]]; then
      run ${pkgs.gnupg}/bin/gpgconf --kill keyboxd gpg-agent
    fi
    unset GNUPGHOME
  '';

  programs.gpg = {
    enable = true;
    mutableKeys = true;
    mutableTrust = true;
    publicKeys = map (name: {
      source = "${gpgKeysDir}/${name}";
      trust = "ultimate";
    }) ascFiles;
  };

  services.gpg-agent = {
    enable = true;
    defaultCacheTtl = 1800;
    maxCacheTtl = 7200;
    enableFishIntegration = true;
    enableSshSupport = false;
    pinentry.package = if isWsl then pkgs.pinentry-curses else pkgs.pinentry-qt;
    extraConfig = ''
      # Allow loopback pinentry for non-interactive scenarios
      allow-loopback-pinentry
      # Better security settings
      default-cache-ttl-ssh 1800
      max-cache-ttl-ssh 7200
    '';
  };
}
