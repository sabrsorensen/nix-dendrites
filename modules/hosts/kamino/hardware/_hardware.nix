{
  config,
  lib,
  bootUuid,
  rootFsUuid,
  rootLuksUuid,
  swapLuksUuid,
  swapUuid,
  ...
}:
{
  boot = {
    kernelParams = [ "video=1920x1080@60" ];
    extraModulePackages = [ ];
    loader = {
      efi.canTouchEfiVariables = true;
      systemd-boot = {
        enable = true;
        # The 1 GB ESP holds ~200 MB per distinct initrd; without a limit it filled up.
        configurationLimit = 6;
      };
    };
    initrd = {
      availableKernelModules = [
        "xhci_pci"
        "nvme"
      ];
      kernelModules = [ ];
      luks.devices = {
        "luks-${rootLuksUuid}" = {
          device = lib.mkForce "/dev/disk/by-uuid/${rootLuksUuid}";
          allowDiscards = true;
        };
        "luks-${swapLuksUuid}" = {
          device = lib.mkForce "/dev/disk/by-uuid/${swapLuksUuid}";
          allowDiscards = true;
        };
      };
    };
    kernelModules = [ "kvm-intel" ];
    binfmt.emulatedSystems = [ "aarch64-linux" ];
  };
  fileSystems = {
    "/" = {
      device = "/dev/disk/by-uuid/${rootFsUuid}";
      fsType = "ext4";
      options = [
        "noatime"
        "nodiratime"
        "discard"
      ];
    };
    "/boot" = {
      device = "/dev/disk/by-uuid/${bootUuid}";
      fsType = "vfat";
      options = [
        "fmask=0077"
        "dmask=0077"
      ];
    };
  };
  swapDevices = [ { device = "/dev/disk/by-uuid/${swapUuid}"; } ];
  hardware = {
    cpu.intel.updateMicrocode = lib.mkDefault config.hardware.enableRedistributableFirmware;
    # Quadro P520 (Pascal, render-only Optimus card) is unusable, so
    # features.nvidia is off and the default nouveau driver binds it instead.
    # - The open nvidia module can't probe it: Pascal has no GSP.
    # - open = false + legacy_580 (the last Pascal branch) loaded, but hit
    #   Xid 62 with an identical signature on nearly every boot, 30s-11min in,
    #   plus Xid 31 MMU faults and suspend hangs (journal, 2026-09-20). That
    #   was in PRIME sync mode; offload mode was never tried. Most likely the
    #   card itself is failing.
    # - Nouveau is stable but can't reclock Pascal ("pmu: firmware
    #   unavailable"), so it's slower than the iGPU.
    # - Nouveau binds but hangs: any Vulkan/DRM client that opens the card
    #   (Zed's wgpu adapter probe, niri) wakes it, and channel setup/teardown
    #   times out in nv50_runl_wait (10s each, repeatedly). Zed took 35s-2min
    #   to open its first window (2026-11-28).
    # So nouveau is blacklisted and the card sits unbound. The PCI core can
    # still runtime-suspend an unbound device if its power/control is "auto",
    # which the udev rule below sets for the card's functions.
    nvidia.prime = {
      intelBusId = "PCI:0@0:2:0";
      nvidiaBusId = "PCI:108@0:0:0";
    };
  };
  boot.blacklistedKernelModules = [ "nouveau" ];
  services.udev.extraRules = ''
    ACTION=="add", SUBSYSTEM=="pci", KERNEL=="0000:6c:00.*", ATTR{vendor}=="0x10de", ATTR{power/control}="auto"
  '';
  networking.networkmanager.enable = true;
}
