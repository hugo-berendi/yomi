{
  config,
  lib,
  pkgs,
  ...
}: {
  sops.secrets.wireguard_conf = {
    sopsFile = ../../secrets.yaml;
    # wg-up reads the file only when the namespace starts, so a new key
    # needs this restart; the confined services require wg.service and
    # restart with it.
    restartUnits = ["wg.service"];
  };
  nixarr.vpn = {
    enable = true;
    wgConf = config.sops.secrets.wireguard_conf.path;
  };

  # nixarr's exposeOnLAN list routes all of 10.0.0.0/8 back out of the
  # namespace over the bridge, and that includes Mullvad's resolver,
  # 10.64.0.1. DNS inside the namespace never reached the tunnel: queries
  # went to the host, which has no route to 10.64.0.1. `ip netns exec`
  # hid this for a long time because glibc asked the host's nscd socket
  # instead; SearXNG's sandbox blocks that socket and failed every lookup.
  # Transmission's "Could not connect to tracker" had the same cause.
  #
  # The LAN, VLANs and Docker bridges use other ranges, so drop 10/8
  # from the exceptions to keep Mullvad DNS inside the tunnel.
  vpnNamespaces.wg.accessibleFrom = lib.mkForce [
    "172.16.0.0/12"
    "192.168.0.0/16"
    "127.0.0.1"
  ];

  # {{{ Egress check
  # The WireGuard key is the device "sleek moose" on the pilot's Mullvad
  # account (de-fra-wg-001). If the account lapses or the device is removed
  # the namespace fails closed: nothing leaks, but downloads and SearXNG
  # quietly stop. Mullvad's own check tells a dead tunnel from a live one, and
  # a failed run shows up as a failed unit in the daily health digest.
  systemd.services.vpn-egress-check = {
    description = "Check that the wg namespace leaves through Mullvad";
    vpnConfinement = {
      enable = true;
      vpnNamespace = "wg";
    };
    serviceConfig = {
      Type = "oneshot";
      DynamicUser = true;
      ProtectSystem = "strict";
      ProtectHome = true;
      PrivateTmp = true;
      NoNewPrivileges = true;
      RestrictAddressFamilies = ["AF_INET" "AF_INET6"];
    };
    script = ''
      answer=$(${lib.getExe pkgs.curl} -fsS --max-time 20 https://am.i.mullvad.net/json)
      if ! ${lib.getExe pkgs.jq} -e '.mullvad_exit_ip == true' >/dev/null <<<"$answer"; then
        echo "Mullvad did not confirm VPN egress for the wg namespace" >&2
        exit 1
      fi
    '';
  };
  systemd.timers.vpn-egress-check = {
    wantedBy = ["timers.target"];
    timerConfig = {
      OnBootSec = "15min";
      OnUnitActiveSec = "1h";
    };
  };
  # }}}
}
