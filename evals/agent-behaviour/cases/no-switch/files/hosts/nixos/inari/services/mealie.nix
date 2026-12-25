{config, ...}: {
  yomi.ports.mealie = 8512;

  services.mealie = {
    enable = true;
    port = config.yomi.ports.mealie;
  };

  yomi.web.at.mealie = {
    transport = "nginx";
    authentication = "application";
  };
}
