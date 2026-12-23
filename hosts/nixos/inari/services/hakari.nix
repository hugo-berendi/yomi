{
  config,
  inputs,
  ...
}: {
  # Personal benchmark for the models behind the subscriptions; see the hakari
  # repository. It runs the CLIs from llm-agents that the coding agents use too.
  imports = [inputs.hakari.nixosModules.default];

  yomi.ports.hakari = 8527;

  # Root evaluates main every night without an SSH key (auto-upgrade.nix), so
  # the private source has to be in the store already. A build on inari, CI's
  # included, puts it there, and this keeps it from being collected.
  system.extraDependencies = [inputs.hakari.outPath];

  # No login of its own, and starting a run spends the subscriptions, so it
  # listens on localhost only and nginx serves it (LAN and NetBird) behind
  # Pocket ID. Pocket ID's "LAN sign-in" client needs
  # https://hakari.hugo-berendi.de/oauth2/callback.
  yomi.web.at.hakari = {
    transport = "nginx";
    authentication = "proxy";
    proxyAddress = "127.0.0.1";
    # Every path needs the sign-in, so a health check would only see the
    # redirect to Pocket ID.
    monitor.enable = false;
    homepage = {
      group = "Tooling";
      name = "Hakari";
      icon = "mdi-scale-balance";
      description = "Model benchmark";
    };
  };

  services.hakari = {
    enable = true;
    port = config.yomi.ports.hakari;
    upstream = {
      url = "http://127.0.0.1:${toString config.yomi.ports.cliproxyapi}";
      keyFile = config.sops.secrets.cliproxyapi_api_key.path;
    };
  };
}
