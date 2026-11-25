{
  config,
  pkgs,
  ...
}:
let
  pkg = pkgs.callPackage ../../services/media-health/_package.nix { };
  root = "/mnt/media";
in
{
  assertions = [
    {
      assertion = config.my.host.features.smbMedia;
      message = "my.host.features.mediaReview needs my.host.features.smbMedia (the /mnt/media share).";
    }
  ];

  # The laptops only read the stores and write decisions; every Sonarr/Radarr call happens on
  # Atlas, so this config carries no URLs and no secrets.
  environment.etc."media-health/config.json".text = builtins.toJSON {
    data_root = root;
    stores = {
      downloads = "${root}/downloads/split";
      library = "${root}/downloads/split-library";
    };
    roots = {
      downloads = "${root}/downloads/completed/sonarr";
      library = root;
    };
  };

  environment.systemPackages = [
    pkg
    (pkgs.makeDesktopItem {
      name = "media-review";
      desktopName = "Media Review";
      comment = "Review splits, approve imports and see the media-health queue";
      exec = "media-review";
      icon = "video-x-generic";
      categories = [
        "AudioVideo"
        "Video"
      ];
    })
  ];
}
