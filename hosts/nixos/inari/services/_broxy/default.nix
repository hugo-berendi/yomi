{
  config,
  lib,
  inputs,
  pkgs,
  ...
}: let
  pilot = config.yomi.pilot.name;
  user = config.users.users.${pilot};
  ports = config.yomi.ports;
  stateDir = "/var/lib/broxy";
  url = "http://127.0.0.1:${toString ports.broxy-api}";
  claude = import ../../../../../home/features/cli/ai/claude-code-package.nix {inherit inputs pkgs;};
  proxy = import ../../../../../home/features/cli/ai/subscription-proxy.nix;
  canary = pkgs.writeShellApplication {
    name = "broxy-claude-canary";
    runtimeInputs = [pkgs.curl];
    text = ''
      key_file="$HOME/${proxy.keyFile}"
      if [[ ! -r "$key_file" ]]; then
        printf 'Cannot read the subscription proxy key at %s\n' "$key_file" >&2
        exit 1
      fi
      curl --fail --silent --show-error --max-time 2 ${url}/healthz >/dev/null
      unset ANTHROPIC_API_KEY
      export ANTHROPIC_BASE_URL=${url}
      ANTHROPIC_AUTH_TOKEN="$(<"$key_file")"
      export ANTHROPIC_AUTH_TOKEN
      exec ${lib.getExe claude} "$@"
    '';
  };
in {
  # Import this with the matching Broxy module when building a canary generation.
  yomi.ports = {
    broxy-api = 8530;
    broxy = 8531;
    broxy-core = 8532;
  };

  services.broxy = {
    enable = true;
    user = pilot;
    port = ports.broxy-api;
    webPort = ports.broxy;
    corePort = ports.broxy-core;
    allAddresses = false;
    # Resolve provider addresses through Inari's dnsmasq.
    resolver = "127.0.0.1";
    keyFile = config.sops.secrets.cliproxyapi_api_key.path;
    credentialsDir = "${user.home}/.cli-proxy-api";
    # CLIProxyAPI refreshes this directory. Broxy reads it without refreshing.
    ownLogins = false;
    fallback = "http://127.0.0.1:${toString ports.cliproxyapi}";
  };

  systemd.services.broxy.unitConfig.RequiresMountsFor = [config.services.broxy.credentialsDir];

  yomi.persistence.at.state.apps.broxy.directories = [
    {
      directory = stateDir;
      user = pilot;
      inherit (user) group;
      mode = "0700";
    }
  ];

  # Add https://broxy.hugo-berendi.de/oauth2/callback to Pocket ID's LAN sign-in client.
  yomi.web.at.broxy = {
    transport = "nginx";
    authentication = "proxy";
    proxyAddress = "127.0.0.1";
    homepage = {
      group = "Tooling";
      name = "Broxy";
      icon = "mdi-chart-timeline-variant";
      description = "Subscription usage and limits";
    };
  };

  services.prometheus.scrapeConfigs = [
    {
      job_name = "broxy";
      scrape_interval = "15s";
      static_configs = [{targets = ["127.0.0.1:${toString ports.broxy}"];}];
      # Broxy exports the legacy metric names. Keep the two data sources distinct while both run.
      metric_relabel_configs = [
        {
          source_labels = ["__name__"];
          target_label = "__name__";
          regex = "cliproxyapi_(.*)";
          replacement = "broxy_\${1}";
        }
      ];
    }
  ];

  environment.systemPackages = [canary];
}
