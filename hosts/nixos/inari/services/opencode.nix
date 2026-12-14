{config, ...}: let
  port = config.yomi.ports.opencode;
  pilot = config.yomi.pilot.name;
in {
  # The local T3 pairing file is optional. Require Pocket ID at the LAN proxy.
  yomi.web.at.code = {
    inherit port;
    transport = "nginx";
    authentication = "proxy";
    homepage = {
      group = "Tooling";
      name = "OpenCode";
      icon = "mdi-console";
      description = "Coding agent workspace";
    };
  };

  users.users.${pilot}.linger = true;
}
