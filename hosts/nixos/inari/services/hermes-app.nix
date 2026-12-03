{config, ...}: {
  yomi.ports.hermes-app = 8407;
  yomi.web.at.hermes-app = {
    transport = "nginx";
    authentication = "application";
    # The Webapp accepts 16 MiB files plus multipart metadata.
    clientMaxBodySize = "20m";
  };

  # Serve the bundled Desktop workspace from the gateway's own listener.
  # Its public URL engages the same Pocket ID provider as the dashboard.
  services.hermes-agent.settings.webapp = {
    enabled = true;
    host = "127.0.0.1";
    port = config.yomi.ports.hermes-app;
    public_url = config.yomi.web.at.hermes-app.url;
  };

  services.nginx.virtualHosts.${config.yomi.web.at.hermes-app.host}.locations."/".extraConfig = ''
    proxy_buffering off;
    proxy_read_timeout 1h;
  '';
}
