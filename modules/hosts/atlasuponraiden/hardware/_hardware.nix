{
  config,
  lib,
  pkgs,
  domain,
  ...
}:
{
  boot = {
    initrd = {
      availableKernelModules = [
        "ahci"
        "xhci_pci"
        "nvme"
        "sd_mod"
        "thunderbolt"
      ];
      includeDefaultModules = true;
      kernelModules = [ "nvme" ];
    };
    kernelModules = [
      "kvm-intel"
      "i915"
    ];
    loader = {
      efi.canTouchEfiVariables = true;
      systemd-boot = {
        enable = true;
        consoleMode = "max";
        extraInstallCommands = ''
          if [ -d /boot2 ]; then
            ${pkgs.rsync}/bin/rsync -a --delete /boot/ /boot2/
          fi
        '';
      };
    };
    swraid = {
      enable = true;
      mdadmConf = "MAILADDR admin@${domain}";
    };
  };
  programs.msmtp.enable = true;
  # Stopgap for the Dec 2026 hard freezes: the i9-13900K (Raptor Lake, Vmin-shift prone) ships
  # at 253 W/253 W and sat at TjMax daily. Cap it to Intel's baseline profile (PL1 125 W, PL2
  # 188 W) until the BIOS is set to match; then this unit becomes a no-op and can go.
  systemd.services.cpu-power-cap = {
    description = "Cap CPU package power (RAPL PL1/PL2)";
    wantedBy = [ "multi-user.target" ];
    after = [ "systemd-modules-load.service" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
    };
    path = [ pkgs.coreutils ];
    script = ''
      d=/sys/class/powercap/intel-rapl:0
      set_limit() {
        echo "$2" > "$d/constraint_$1_power_limit_uw"
        got=$(cat "$d/constraint_$1_power_limit_uw")
        if [ "$got" != "$2" ]; then
          echo "constraint $1: wrote $2, reads $got (RAPL locked by BIOS?)" >&2
          exit 1
        fi
      }
      set_limit 0 125000000
      set_limit 1 188000000
      echo "CPU package power capped: PL1 125 W, PL2 188 W"
    '';
  };
  hardware.cpu.intel.updateMicrocode = lib.mkDefault config.hardware.enableRedistributableFirmware;
  networking = {
    networkmanager.enable = true;
    useDHCP = lib.mkDefault true;
  };
}
