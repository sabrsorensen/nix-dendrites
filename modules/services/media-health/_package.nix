{
  lib,
  python3Packages,
  ffmpeg,
  mkvtoolnix-cli,
  tesseract,
  mpv,
  intel-media-driver,
}:
python3Packages.buildPythonApplication {
  pname = "media-health";
  version = "0.1.0";
  pyproject = true;

  src = ./_src;

  build-system = [ python3Packages.setuptools ];
  dependencies = [ python3Packages.tkinter ];

  # Everything shells out to these by bare name. VAAPI decoding/encoding on
  # AtlasUponRaiden's UHD 770 needs the iHD driver, which the host doesn't
  # install system-wide.
  makeWrapperArgs = [
    "--prefix"
    "PATH"
    ":"
    (lib.makeBinPath [
      ffmpeg
      mkvtoolnix-cli
      tesseract
      mpv
    ])
    "--set-default"
    "LIBVA_DRIVERS_PATH"
    "${intel-media-driver}/lib/dri"
    "--set-default"
    "LIBVA_DRIVER_NAME"
    "iHD"
  ];

  # Media tests generate tiny clips with ffmpeg's lavfi sources.
  nativeCheckInputs = [
    python3Packages.pytestCheckHook
    ffmpeg
    mkvtoolnix-cli
    tesseract
  ];

  meta = {
    description = "Self-healing Plex library tools (scan, split, fix, monitor) and the media-review GUI";
    mainProgram = "media-health";
  };
}
