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
  inherit (config.services.broxy) takeOver;
  apiPort =
    if takeOver
    then ports.cliproxyapi
    else ports.broxy-api;
  url = "http://127.0.0.1:${toString apiPort}";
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
  yomi.ports = {
    broxy-api = 8530;
    broxy = 8531;
    broxy-core = 8532;
    broxy-protocol = 8533;
    broxy-queue = 8534;
  };

  services.broxy = {
    enable = true;
    # Set to false to go back to CLIProxyAPI, which keeps its logins and state.
    takeOver = true;
    user = pilot;
    port = apiPort;
    webPort = ports.broxy;
    corePort = ports.broxy-core;
    allAddresses = takeOver;
    # Resolve provider addresses through Inari's dnsmasq.
    resolver = "127.0.0.1";
    keyFile = config.sops.secrets.cliproxyapi_api_key.path;
    credentialsDir = "${user.home}/.cli-proxy-api";
    copilot.credentialsDir = config.services.broxy.credentialsDir;
    # Google refuses these logins for anything but its own app, and nothing
    # refreshes them after the takeover. Do not offer models that cannot answer.
    antigravity.credentialsDir = lib.mkIf (!takeOver) config.services.broxy.credentialsDir;
    ownLogins = takeOver;
    protocolPort = ports.broxy-protocol;
    queuePort = ports.broxy-queue;
    managementKeyFile = config.sops.secrets.cliproxyapi_management_key.path;
    prometheus.enable = true;
    # What CLIProxyAPI counted belongs on the page too. After the takeover the
    # first run brings in its last hours, and later ones find nothing new.
    history.usage = {
      enable = true;
      instance = "127.0.0.1:${toString ports.cliproxyapi-metrics}";
      claudeSessions = "${user.home}/.claude/projects";
      codexSessions = "${user.home}/.codex/sessions";
      t3Cache = "${user.home}/.t3/userdata/usage-scan-cache-v21.json";
    };
    history.prometheus = {
      enable = true;
      url = "http://127.0.0.1:${toString ports.prometheus}";
      # Match the provider, priority and series names in cliproxyapi/usage.py.
      accounts = [
        {
          provider = "claude";
          priority = 10;
          label = "Claude Stamm Phoenix";
        }
        {
          provider = "claude";
          priority = 0;
          label = "Claude Work";
        }
        {
          provider = "codex";
          priority = 10;
          label = "ChatGPT Stamm Phoenix";
        }
        {
          provider = "codex";
          priority = 0;
          label = "ChatGPT Personal";
        }
      ];
    };
  };

  # Home Manager and the system manager can switch in either order. Never
  # refresh the shared credentials while the old listener is still running.
  # Wait for it here: a start that fails takes the units that require broxy
  # down with it, and CLIProxyAPI may take up to 90 s to end its streams.
  systemd.services.broxy = lib.mkIf takeOver {
    serviceConfig.TimeoutStartSec = 240;
    preStart = lib.mkBefore ''
      ${pkgs.python3}/bin/python3 - <<'PYTHON'
      import socket, sys, time
      deadline = time.monotonic() + 150
      while True:
          with socket.socket() as listener:
              listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
              try:
                  listener.bind(("0.0.0.0", ${toString apiPort}))
                  break
              except OSError as error:
                  if time.monotonic() >= deadline:
                      sys.exit(f"Port ${toString apiPort} is still in use: {error}")
          time.sleep(0.5)
      PYTHON
    '';
  };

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

  environment.systemPackages = [canary];
}
