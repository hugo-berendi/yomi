# NUT watches the APC Back-UPS BE650G2-GR on USB and shuts inari down cleanly
# when the UPS reports a low battery during an outage.
#
# The BE650G2 is a Back-UPS ES model, which NUT drives with usbhid-ups
# (share/driver.list of the pinned nut). upsd and upsmon run on this host only
# and upsd listens on loopback, so nothing here is exposed to the LAN.
#
# On the way down the ups-killpower unit tells the UPS to cut its
# outlets, so inari comes back by itself when mains power returns, provided the
# firmware is set to power on after AC loss.
{config, ...}: {
  sops.secrets.nut_upsmon_password.sopsFile = ./secrets.yaml;

  power.ups = {
    enable = true;
    mode = "standalone";
    ups.apc = {
      driver = "usbhid-ups";
      port = "auto";
      description = "APC Back-UPS BE650G2-GR";
      # APC's USB vendor ID; keeps the driver off any other HID device.
      directives = ["vendorid = 051d"];
    };
    users.upsmon = {
      passwordFile = config.sops.secrets.nut_upsmon_password.path;
      upsmon = "primary";
    };
    upsmon.monitor.apc = {
      user = "upsmon";
      type = "primary";
    };
  };
}
