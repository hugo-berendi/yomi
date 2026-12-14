{
  config,
  pkgs,
  inputs,
  ...
}: let
  pilot = config.yomi.pilot.name;
  port = config.yomi.ports.t3code-frontend;
  # The frontend checkout (hugo-berendi/t3code-custom). Its Vite server lets the
  # T3 desktop app on other machines load the custom frontend with live edits.
  checkout = "/home/${pilot}/projects/t3code-custom";
  node = pkgs.callPackage "${inputs.t3code-nix}/pkgs/t3code-node.nix" {};
in {
  # {{{ Ports
  yomi.ports.t3code-frontend = 8611;
  # }}}

  # A LAN grant, which inari also extends to NetBird peers. Paste
  # http://<inari's NetBird IP>:8611 into the desktop app's View > Use Custom
  # Frontend. It serves frontend code only; the backend still requires sign-in.
  yomi.network.exposure.t3code-frontend.interface = "br0";

  systemd.services.t3code-frontend = {
    description = "Vite server for the custom T3 Code frontend";
    after = ["network-online.target" "netbird.service"];
    wants = ["network-online.target"];
    wantedBy = ["multi-user.target"];
    # Dependencies come from `pnpm install` in the checkout; skip quietly until then.
    unitConfig.ConditionPathExists = "${checkout}/node_modules/.bin/vp";
    path = [node pkgs.bash pkgs.coreutils pkgs.git];
    serviceConfig = {
      User = pilot;
      WorkingDirectory = "${checkout}/apps/web";
      ExecStart = "${checkout}/node_modules/.bin/vp dev --host 0.0.0.0 --port ${toString port} --strictPort";
      Restart = "on-failure";
      RestartSec = 5;
    };
  };
}
