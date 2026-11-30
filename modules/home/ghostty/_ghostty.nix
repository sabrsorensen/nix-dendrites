{ ... }:
{
  programs.ghostty = {
    enable = true;
    enableBashIntegration = true;
    enableFishIntegration = true;
    installVimSyntax = true;
    settings = {
      # TODO: fill in Ghostty settings (see `ghostty +show-config --default --docs`).
      theme = "Night Owl";
      background-opacity = "0.95";
      gtk-wide-tabs = false;
      link-url = true;
      link-previews = true;
      maximize = true;
      # On SSH, install the xterm-ghostty terminfo on the remote (ssh-terminfo),
      # falling back to TERM=xterm-256color if that fails (ssh-env). Covers
      # hosts outside this flake; flake hosts already ship it via system/base.
      shell-integration-features = "ssh-env,ssh-terminfo";
    };
  };
}
