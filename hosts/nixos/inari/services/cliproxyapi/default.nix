{
  config,
  lib,
  pkgs,
  ...
}: let
  pilot = config.yomi.pilot.name;
  port = config.yomi.ports.cliproxyapi;
  metricsPort = config.yomi.ports.cliproxyapi-metrics;
  usageExporter = builtins.path {
    path = ./usage.py;
    name = "cliproxyapi-usage.py";
  };
  # Address, port and key path the client wrappers use.
  proxy = import ../../../../../home/features/cli/ai/subscription-proxy.nix;
  # The pinned Go compiler is too old for this release. Use upstream's
  # plugin-enabled Linux build until nixpkgs supplies a recent enough Go.
  package = pkgs.stdenv.mkDerivation (finalAttrs: {
    pname = "cliproxyapi";
    version = "8.0.44";
    src = pkgs.fetchurl {
      url = "https://github.com/router-for-me/CLIProxyAPI/releases/download/v${finalAttrs.version}/CLIProxyAPI_${finalAttrs.version}_linux_amd64.tar.gz";
      sha256 = "3957c34fe4a95a37f5997ab63d78dca431fa1521997d7c2ab3bdfe169ad89307";
    };
    nativeBuildInputs = [pkgs.autoPatchelfHook];
    dontUnpack = true;
    installPhase = ''
      mkdir -p "$out/bin"
      tar -xzf "$src" -C "$out/bin" cli-proxy-api
      mv "$out/bin/cli-proxy-api" "$out/bin/cliproxyapi"
    '';
    meta.mainProgram = "cliproxyapi";
  });
  # The proxy reads upstream's catalog through a copy that catalog.py repairs
  # (no repeated ids) and completes with the Claude models the subscription
  # already serves. The proxy rereads the file only every three hours, so
  # "restart" restarts it when the copy gained a model; that drops requests
  # in flight, so it happens only then.
  catalogFile = "${config.users.users.${pilot}.home}/.cache/cliproxyapi/models.json";
  catalogScript = builtins.path {
    path = ./catalog.py;
    name = "cliproxyapi-catalog.py";
  };
  fetchCatalog = lib.getExe (pkgs.writeShellApplication {
    name = "cliproxyapi-fetch-catalog";
    runtimeInputs = [pkgs.systemd];
    text = ''
      wait=0
      if [ "''${1:-}" = restart ]; then
        wait=60
      fi
      status=0
      ${lib.getExe pkgs.python3} -I ${catalogScript} ${catalogFile} ${toString port} ${managementKeyPath} "$wait" || status=$?
      if [ "$status" = 3 ]; then
        if [ "''${1:-}" = restart ]; then
          systemctl --user try-restart cliproxyapi.service
        fi
        exit 0
      fi
      exit "$status"
    '';
  });
  plugin = pkgs.cliproxyapi-copilot-plugin;
  managementKeyPath = config.sops.secrets.cliproxyapi_management_key.path;
  apiKeyPath = config.sops.secrets.cliproxyapi_api_key.path;
  anthropicApiKeyPath = config.sops.secrets.cliproxyapi_anthropic_api_key.path;

  # v8 layout (config.example.yaml of the pinned release).
  configTemplate = (pkgs.formats.yaml {}).generate "cliproxyapi-config.yaml" {
    config-version = 8;
    server = {
      # All interfaces: loopback for opencode and the management poller, br0
      # and NetBird for the other machines. nftables admits br0 only through
      # the grant below and wt0 because it gets the LAN's ports; nothing else.
      host = "";
      inherit port;
    };
    access.api-keys = ["__CLIPROXYAPI_API_KEY__"];
    api-keys.claude = [
      {
        name = "anthropic-api";
        prefix = "api";
        keys = [{api-key = "__CLIPROXYAPI_ANTHROPIC_API_KEY__";}];
      }
    ];
    models.catalog = catalogFile;
    management = {
      allow-remote = false;
      secret-key = "__CLIPROXYAPI_MANAGEMENT_KEY__";
    };
    oauth.auth-dir = "~/.cli-proxy-api";
    observability.usage = {
      usage-statistics-enabled = true;
      redis-usage-queue-retention-seconds = 3600;
    };
    # The scheduler always picks from the highest "priority" (a field in each
    # auth file) that has a ready credential, and only falls to a lower one
    # while the higher are cooling down after a quota error
    # (sdk/cliproxy/auth/scheduler.go, pickReadyLocked). The extra accounts
    # carry priority 10, the main ones none (0), so the extras are spent
    # first. fill-first keeps that order within a tier as well.
    routing.strategy = "fill-first";
    plugins = {
      enabled = true;
      dir = "${plugin}";
      configs.cliproxyapi-copilot = {
        enabled = true;
        priority = 100;
        github_client_id = "Iv1.b507a08c87ecfe98";
        github_scope = "read:user";
        github_base_url = "https://github.com";
        github_api_url = "https://api.github.com";
        copilot_api_url = "https://api.githubcopilot.com";
        oauth_timeout_seconds = 900;
        model_cache_ttl_seconds = 600;
        token_expiry_buffer_seconds = 300;
        # Only OpenAI's gpt-4.1/gpt-4o family is selectable on a Copilot
        # Student/Free plan; everything else 400s server-side as
        # model_not_supported, so there is nothing else to exclude here.
        excluded_model_prefixes = [];
      };
    };
  };
in {
  # {{{ Ports
  yomi.ports = {
    cliproxyapi = proxy.port;
    cliproxyapi-metrics = 8522;
  };
  services.prometheus.scrapeConfigs = [
    {
      job_name = "cliproxyapi";
      scrape_interval = "15s";
      scrape_timeout = "10s";
      static_configs = [{targets = ["127.0.0.1:${toString metricsPort}"];}];
    }
  ];
  services.grafana.provision.dashboards.settings.providers = [
    {
      name = "cliproxyapi";
      type = "file";
      options.path = pkgs.linkFarm "cliproxyapi-dashboards" [
        {
          name = "usage.json";
          path = import ./dashboard.nix {inherit pkgs;};
        }
      ];
    }
  ];
  # The proxy spends paid subscriptions, so the key is what keeps the rest of
  # the LAN out; it lives in sops and is never in the store.
  yomi.network.exposure.cliproxyapi.interface = "br0";
  # }}}
  sops.secrets = {
    cliproxyapi_management_key = {
      sopsFile = ../../secrets.yaml;
      owner = pilot;
    };
    cliproxyapi_api_key = {
      sopsFile = ./secrets.yaml;
      owner = pilot;
    };
    cliproxyapi_anthropic_api_key = {
      sopsFile = ./secrets.yaml;
      owner = pilot;
    };
  };

  home-manager.users.${pilot} = {config, ...}: {
    systemd.user.services.cliproxyapi-usage = {
      Unit = {
        Description = "CLIProxyAPI account usage exporter";
        After = ["cliproxyapi.service"];
      };
      Service = {
        ExecStart = "${lib.getExe pkgs.python3} ${usageExporter} ${toString port} ${toString metricsPort} ${managementKeyPath}";
        Restart = "on-failure";
        RestartSec = 2;
      };
      Install.WantedBy = ["default.target"];
    };
    yomi.persistence.at.state.apps.cliproxyapi.directories = [
      "${config.home.homeDirectory}/.cli-proxy-api"
    ];

    # Where the Claude Code and Codex wrappers look; other machines get a copy
    # of the key at the same path by hand.
    home.file.${proxy.keyFile}.source = config.lib.file.mkOutOfStoreSymlink apiKeyPath;

    # Surfaced through t3code's existing OpenCode provider driver, which
    # queries this same opencode instance's connected-provider inventory.
    # Ceiling is the gpt-4.1/gpt-4o family: Copilot's backend rejects any
    # other explicit model on a Student/Free auto-only plan.
    programs.opencode.settings.provider.cliproxy = {
      npm = "@ai-sdk/openai-compatible";
      name = "GitHub Copilot (CLIProxyAPI)";
      options = {
        baseURL = "http://127.0.0.1:${toString port}/v1";
        # opencode reads the file when it loads its config.
        apiKey = "{file:~/${proxy.keyFile}}";
      };
      models = {
        "gpt-4.1" = {};
        "gpt-4o" = {};
        "gpt-4o-mini" = {};
      };
    };

    systemd.user.services.cliproxyapi = {
      Unit = {
        Description = "CLIProxyAPI (subscription and Copilot bridge for the coding agents)";
        After = ["network.target"];
      };
      Service = {
        RuntimeDirectory = "cliproxyapi";
        # The proxy fetches its model catalog once at start and then every
        # three hours (internal/registry/model_updater.go). Without DNS at
        # start it keeps the release's built-in catalog, and Codex lost
        # gpt-6.2-sol and the other newer models until the next refresh.
        # Waiting here does not work: a switch stops dnsmasq and AdGuard,
        # runs Home Manager, and starts them only after it finishes, so a
        # wait in this unit holds DNS down until it times out (2026-12-11:
        # dnsmasq stopped 10:46:45, the wait gave up 10:50:58, dnsmasq
        # started 10:51:00). Start now and let cliproxyapi-dns-retry restart
        # the proxy once DNS answers.
        ExecStartPost = [
          (lib.getExe (pkgs.writeShellApplication {
            name = "cliproxyapi-check-dns";
            runtimeInputs = [pkgs.getent pkgs.systemd];
            text = ''
              getent hosts raw.githubusercontent.com >/dev/null ||
                systemctl --user start --no-block cliproxyapi-dns-retry.service
            '';
          }))
          # Before the start the proxy cannot ask Anthropic which Claude models
          # exist, so a copy without them (the first start on 2026-12-22)
          # lacked claude-opus-5-6 until the hourly run. Ask once it answers;
          # a new model restarts it once, and that run finds nothing new.
          "${pkgs.systemd}/bin/systemctl --user start --no-block cliproxyapi-catalog.service"
        ];
        ExecStartPre = [
          # "-": without DNS the proxy starts on the previous copy or its
          # built-in catalog, and cliproxyapi-dns-retry restarts it later.
          "-${fetchCatalog}"
          (lib.getExe (pkgs.writeShellApplication {
            name = "cliproxyapi-render-config";

            runtimeInputs = [pkgs.coreutils pkgs.python3];
            text = ''
              ${pkgs.python3}/bin/python3 - ${configTemplate} "$RUNTIME_DIRECTORY/config.yaml" ${managementKeyPath} ${apiKeyPath} ${anthropicApiKeyPath} <<'PY'
              import json
              from pathlib import Path
              import sys

              template_path, output_path, *secret_paths = sys.argv[1:]
              placeholders = (
                  "__CLIPROXYAPI_MANAGEMENT_KEY__",
                  "__CLIPROXYAPI_API_KEY__",
                  "__CLIPROXYAPI_ANTHROPIC_API_KEY__",
              )
              template = Path(template_path).read_text()
              for placeholder, secret_path in zip(placeholders, secret_paths, strict=True):
                  secret = Path(secret_path).read_text().rstrip("\n")
                  if not secret or "\n" in secret or "\r" in secret:
                      raise SystemExit(f"Empty or multiline secret: {secret_path}")
                  marker = next(
                      (candidate for candidate in (json.dumps(placeholder), f"'{placeholder}'", placeholder)
                       if template.count(candidate) == 1),
                      None,
                  )
                  if marker is None:
                      raise SystemExit(f"Missing config placeholder: {placeholder}")
                  template = template.replace(marker, json.dumps(secret))
              Path(output_path).write_text(template)
              PY
              chmod 600 "$RUNTIME_DIRECTORY/config.yaml"
            '';
          }))
        ];
        ExecStart = "${lib.getExe package} -config %t/cliproxyapi/config.yaml";
        Restart = "always";
        RestartSec = 2;
      };
      Install.WantedBy = ["default.target"];
    };

    systemd.user.services.cliproxyapi-dns-retry = {
      Unit.Description = "Restart CLIProxyAPI once DNS answers, so it fetches its model catalog";
      Service = {
        Type = "oneshot";
        ExecStart = lib.getExe (pkgs.writeShellApplication {
          name = "cliproxyapi-dns-retry";
          runtimeInputs = [pkgs.getent pkgs.coreutils pkgs.systemd];
          text = ''
            # After half an hour the proxy's own three-hourly refresh is close enough.
            for _ in $(seq 1800); do
              if getent hosts raw.githubusercontent.com >/dev/null; then
                exec systemctl --user restart --no-block cliproxyapi.service
              fi
              sleep 1
            done
            echo "DNS still not answering; leaving the catalog to the proxy's next refresh" >&2
          '';
        });
      };
    };

    systemd.user.services.cliproxyapi-catalog = {
      Unit.Description = "Fetch CLIProxyAPI's model catalog and add new Claude models";
      Service = {
        Type = "oneshot";
        ExecStart = "${fetchCatalog} restart";
      };
    };
    systemd.user.timers.cliproxyapi-catalog = {
      Unit.Description = "Fetch CLIProxyAPI's model catalog hourly";
      Timer = {
        OnCalendar = "hourly";
        RandomizedDelaySec = "5m";
      };
      Install.WantedBy = ["timers.target"];
    };
  };
}
