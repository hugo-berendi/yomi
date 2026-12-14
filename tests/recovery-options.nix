{
  pkgs,
  configuration,
}: let
  migrated =
    (configuration.extendModules {
      modules = [
        {
          yomi.inari = {
            rootDataset = "zroot/recovered";
            tpmUnlock = true;
            lanInterface = "enp1s0";
          };
        }
      ];
    }).config;
  manual =
    (configuration.extendModules {
      modules = [{yomi.inari.tpmUnlock = false;}];
    }).config;
  report = {
    root = migrated.fileSystems."/".device;
    state = migrated.fileSystems."/persist/state".device;
    rollback = migrated.boot.initrd.systemd.services.rollback.script;
    clevis = builtins.attrNames migrated.boot.initrd.clevis.devices;
    manualClevis = builtins.attrNames manual.boot.initrd.clevis.devices;
    lan = migrated.systemd.network.networks."30-eno1".matchConfig.Name;
    wifi = migrated.services.hostapd.enable;
    snapshots = builtins.attrNames migrated.services.sanoid.datasets;
  };
in
  assert report.root == "zroot/recovered";
  assert report.state == "zroot/recovered/root/persist/state";
  assert report.rollback == "zfs rollback -r zroot/recovered@blank";
  assert report.clevis == ["zroot/recovered"];
  assert report.manualClevis == [];
  assert builtins.all (
    tool: builtins.any (path: toString path.source == "${pkgs.tpm2-tools}/bin/${tool}") migrated.boot.initrd.systemd.storePaths
  ) ["tpm2_startauthsession" "tpm2_policypcr"];
  assert report.lan == "enp1s0";
  assert !report.wifi;
  assert builtins.elem "zroot/recovered/root/persist/data" report.snapshots;
  assert builtins.elem "zroot/recovered/root/persist/state" report.snapshots;
    pkgs.writeText "yomi-recovery-options.json" (builtins.toJSON report)
