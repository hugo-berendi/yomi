# Flake checks: every host's toplevel plus the scenario tests under tests/.
{
  self,
  pkgs,
  myPkgs,
  dnsPackages,
  optionsDoc,
}: let
  hosts = builtins.attrNames self.nixosConfigurations;
  # Hermes loads more than one plugin (mobile.nix), so pick Ciel's by name.
  cielPlugin = config: pkgs.lib.findFirst (p: p.name == "ciel") (throw "no ciel plugin") config.services.hermes-agent.extraPlugins;
  testSource = paths:
    pkgs.lib.fileset.toSource {
      root = ../.;
      fileset = pkgs.lib.fileset.unions paths;
    };
  pythonSource = testSource [
    ../tests/test_package_repair_request.py
    ../tests/test_t3code_package_repair.py
    ../tests/test_t3code_test_workspace.py
    ../tests/test_t3code_test_transport.py
    ../tests/test_t3code_vm_bootstrap.py
    ../tests/test_t3code_vm_provision.py
    ../scripts/ci/request-package-repair.py
    ../scripts/ops/t3code-test.py
    ../scripts/ops/t3code_workspace
    ../hosts/nixos/inari/services/t3code/repair/launch.py
    ../hosts/nixos/inari/services/t3code/vm/bootstrap.py
    ../hosts/nixos/inari/services/t3code/vm/provision.py
  ];
  jobsSource = testSource [
    ../tests/test_service_jobs.py
    ../hosts/nixos/inari/services/daily-report/report.py
    ../hosts/nixos/inari/services/media/jellyfin-port.sh
    ../hosts/nixos/inari/services/media/spotify-sync/tag.sh
    ../hosts/nixos/inari/services/nextcloud/paperless-handoff.sh
  ];
  # Scenario tests must be able to select network and unlock options
  # even when the recovery wizard's machine-specific overrides exist.
  inariTestConfiguration = self.nixosConfigurations.inari.extendModules {
    modules = [{disabledModules = [../hosts/nixos/inari/recovery-local.nix];}];
  };
in
  (builtins.listToAttrs (
    map (
      hostname: {
        name = "nixos-${hostname}";
        value = self.nixosConfigurations.${hostname}.config.system.build.toplevel;
      }
    )
    hosts
  ))
  // (builtins.listToAttrs (map (hostname: {
    name = "boot-space-${hostname}";
    value = import ../tests/boot-space.nix {
      inherit pkgs;
      configuration = self.nixosConfigurations.${hostname};
    };
  }) ["amaterasu" "inari"]))
  // {
    docker-networks = import ../tests/docker-networks.nix {
      inherit pkgs;
      config = self.nixosConfigurations.inari.config;
    };
    claude-settings = import ../tests/claude-settings.nix {inherit pkgs;};
    sandboxed-test = import ../tests/sandboxed-test.nix {inherit pkgs;};
    sops-recipients =
      pkgs.runCommand "sops-recipient-migration" {
        nativeBuildInputs = [pkgs.age (pkgs.python3.withPackages (ps: [ps.pyyaml]))];
        SOPS_POLICY = ../.sops.yaml;
        SOPS_POLICY_TOOL = ../scripts/ops/sops-recipients.py;
      } ''
        cp ${../tests/test_sops_recipients.py} test_sops_recipients.py
        python3 -m unittest test_sops_recipients
        touch "$out"
      '';
    firewall-reload = import ../tests/firewall-reload.nix {
      inherit pkgs;
      config = self.nixosConfigurations.inari.config;
    };
    web-endpoints = import ../tests/web-endpoints.nix {
      inherit pkgs;
      configuration = self.nixosConfigurations.inari;
    };
    hermes-avatar = let
      webapp = self.nixosConfigurations.inari.config.services.hermes-agent.package.hermesWebapp;
      renderer = webapp.overrideAttrs (old: {
        preBuild =
          (old.preBuild or "")
          + ''
            cp ${../tests/hermes-avatar.tsx} apps/desktop/src/main.tsx
          '';
      });
    in
      pkgs.runCommand "hermes-avatar" {} ''
        export HOME=$TMPDIR
        ${pkgs.nodejs}/bin/node ${../tests/hermes-avatar.cjs} ${renderer} ${pkgs.playwright-driver} ${pkgs.chromium}/bin/chromium
        touch $out
      '';
    hermes-gemini-wav = pkgs.runCommand "hermes-gemini-wav-tests" {} ''
      ${self.nixosConfigurations.inari.config.services.hermes-agent.package.hermesVenv}/bin/python3 ${../hosts/nixos/inari/services/hermes/test_gemini_wav.py}
      touch "$out"
    '';
    hermes-runtime = import ../tests/hermes-runtime.nix {
      inherit pkgs;
      config = self.nixosConfigurations.inari.config;
    };
    # The cross-check rules, and the ciel plugin loaded by Hermes' own plugin manager.
    hermes-ciel-units = let
      cfg = self.nixosConfigurations.inari.config.services.hermes-agent;
    in
      pkgs.runCommand "hermes-ciel-unit-tests" {
        CIEL_PLUGIN = cielPlugin self.nixosConfigurations.inari.config;
        CIEL_PROACTIVE = ../hosts/nixos/inari/services/hermes/proactive;
      } ''
        export PATH=${cfg.package}/bin:$PATH
        ${cfg.package.hermesVenv}/bin/python3 -I ${builtins.path {
          path = ../hosts/nixos/inari/services/hermes/proactive;
          name = "ciel-proactive";
        }}/test_crosscheck_rules.py
        ${cfg.package.hermesVenv}/bin/python3 -I ${builtins.path {
          path = ../hosts/nixos/inari/services/hermes/plugin;
          name = "ciel-plugin-source";
        }}/test_routine.py
        ${cfg.package.hermesVenv}/bin/python3 -I ${../hosts/nixos/inari/services/hermes/plugin/test_plugin.py}
        ${cfg.package.hermesVenv}/bin/python3 -I ${../hosts/nixos/inari/services/hermes/plugin/test_direct_requests.py}
        touch "$out"
      '';
    # Ciel's OpenAI client against loopback mocks, inari's generated settings
    # (live off), and the opt-in wiring: the MCP server and the plugin's gate
    # appear only when enabled; live without a verified hard limit, or with
    # one above the allocation, fails evaluation, and with both a limit and
    # the stored key it passes.
    hermes-ciel-openai = let
      inherit (pkgs) lib;
      inari = self.nixosConfigurations.inari;
      variant = settings: (inari.extendModules {modules = [{yomi.ciel.openai = settings;}];}).config;
      enabled = variant {enable = true;};
      failed = config: map (a: a.message) (lib.filter (a: !a.assertion) config.assertions);
      live = variant {
        enable = true;
        live = true;
      };
      liveReady = variant {
        enable = true;
        live = true;
        billingHardLimit = {
          usdCents = 1600;
          scope = "project";
          verifiedOn = "2026-12-15";
        };
      };
      overLimit = variant {
        enable = true;
        live = true;
        billingHardLimit = {
          usdCents = 1601;
          scope = "project";
          verifiedOn = "2026-12-15";
        };
      };
      inherit (inari.config.system.build.ciel-openai) app settings;
    in
      assert !(inari.config.services.hermes-agent.mcpServers ? openai);
      assert enabled.services.hermes-agent.mcpServers.openai.args == ["mcp"];
      assert failed enabled == [];
      assert lib.any (lib.hasInfix "needs billingHardLimit") (failed live);
      assert failed liveReady == [];
      assert lib.any (lib.hasInfix "needs billingHardLimit") (failed overLimit);
        pkgs.runCommand "hermes-ciel-openai-tests" {
          CIEL_OPENAI_CONFIG_JSON = settings;
          DISABLED_PLUGIN = cielPlugin inari.config;
          ENABLED_PLUGIN = cielPlugin enabled;
        } ''
          cp -r ${builtins.path {
            path = ../hosts/nixos/inari/services/hermes/ciel-openai;
            name = "ciel-openai-tests";
          }} src
          chmod -R u+w src
          ${lib.getExe app.python} -I src/test_ciel_openai.py
          ${lib.getExe app.python} -I - <<'EOF'
          import fnmatch, json, os
          def gated(plugin, tool):
              cfg = json.load(open(os.path.join(os.environ[plugin], "config.json")))
              match = lambda ps: any(fnmatch.fnmatchcase(tool, p) for p in ps)
              return match(cfg["gated_tools"]) and not match(cfg["ungated_tools"])
          for tool in ("speak", "transcribe", "pdf_extract", "index_document", "some_future_tool"):
              assert gated("ENABLED_PLUGIN", f"mcp__openai__{tool}"), tool
          for tool in ("budget_status", "news_digest", "semantic_search", "experiment_run"):
              assert not gated("ENABLED_PLUGIN", f"mcp__openai__{tool}"), tool
          assert "openai" not in open(os.path.join(os.environ["DISABLED_PLUGIN"], "config.json")).read()
          print("gate ok")
          EOF
          touch "$out"
        '';
    hermes-ciel-workflows = import ../tests/hermes-ciel-workflows.nix {
      inherit pkgs;
      config = self.nixosConfigurations.inari.config;
    };
    deployment-health = pkgs.runCommand "deployment-health-tests" {nativeBuildInputs = [pkgs.python3];} ''
      mkdir -p tests scripts/ops
      cp ${../tests/test_deployment_health.py} tests/test_deployment_health.py
      cp ${../scripts/ops/deployment-health.py} scripts/ops/deployment-health.py
      python3 -m unittest discover -s tests -p test_deployment_health.py
      touch "$out"
    '';
    release-upgrade =
      pkgs.runCommand "release-upgrade-tests" {
        nativeBuildInputs = [pkgs.python3 pkgs.openssh pkgs.bash];
      } ''
        mkdir -p tests scripts/ops pkgs/yomi-recover
        cp ${../tests/test_release_upgrade.py} tests/test_release_upgrade.py
        cp ${../scripts/ops/release-upgrade.py} scripts/ops/release-upgrade.py
        cp ${../pkgs/yomi-recover/recover.py} pkgs/yomi-recover/recover.py
        python3 -m unittest discover -s tests -p test_release_upgrade.py
        touch "$out"
      '';
    # Unit tests that load their script from the repository by path.
    python-units = pkgs.runCommand "python-unit-tests" {nativeBuildInputs = [pkgs.python3 pkgs.gitMinimal];} ''
      cd ${pythonSource}
      PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests
      touch "$out"
    '';
    service-jobs =
      pkgs.runCommand "inari-service-jobs" {
        nativeBuildInputs = with pkgs; [python3 bash coreutils findutils gnugrep gnused jq util-linux];
      } ''
        cd ${jobsSource}
        PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_service_jobs
        touch "$out"
      '';
    expose = import ../tests/expose.nix {inherit pkgs self;};
    expose-backup =
      pkgs.runCommand "expose-backup-tests" {
        nativeBuildInputs = [pkgs.python3];
        EXPOSE_BACKUP_HELPER = ../modules/nixos/expose/backup.py;
      } ''
        python ${../tests/expose-backup.py}
        touch "$out"
      '';
    installer = import ../tests/installer.nix {inherit pkgs;};
    recover-tool = import ../tests/recover-tool.nix {inherit pkgs;};
    recover-disks = import ../tests/recover-disks.nix {
      inherit pkgs;
      package = myPkgs.yomi-recover;
    };
    recovery-options = import ../tests/recovery-options.nix {
      inherit pkgs;
      configuration = inariTestConfiguration;
    };
    calendar-sync = import ../tests/calendar-sync.nix {
      inherit pkgs;
      package = self.nixosConfigurations.inari.config.services.vdirsyncer.package;
    };
    persistence = import ../tests/persistence.nix {
      inherit pkgs;
      configurations = self.nixosConfigurations;
    };
    n8n-import = import ../tests/n8n-import.nix {
      inherit pkgs;
      configuration = self.nixosConfigurations.inari;
    };
    n8n-notifications = import ../tests/n8n-notifications.nix {inherit pkgs;};
    custom-options = import ../tests/options.nix {
      inherit pkgs;
      configurations = self.nixosConfigurations;
    };
    zfs-capacity = pkgs.runCommand "zfs-capacity-tests" {nativeBuildInputs = [pkgs.python3];} ''
      mkdir -p tests hosts/nixos/inari/services/zfs
      cp ${../tests/test_zfs_capacity.py} tests/test_zfs_capacity.py
      cp ${../hosts/nixos/inari/services/zfs/capacity.py} hosts/nixos/inari/services/zfs/capacity.py
      python3 tests/test_zfs_capacity.py
      touch $out
    '';
    agent-instructions =
      pkgs.runCommand "agent-instructions-tests" {
        nativeBuildInputs = [pkgs.python3];
        AGENT_INSTRUCTIONS_INSTALLER = ../home/features/cli/ai/install-instructions.py;
      } ''
        python3 ${../tests/test_agent_instructions.py}
        touch $out
      '';
    # Glooko's login and export against intercepted pages in real Chromium,
    # and the n8n workflows run by the installed n8n against local fakes.
    # The scripts find the workflows and the diabetes app beside them in the
    # repository. Keep those relative paths without depending on every host.
  }
  // (let
    inherit (myPkgs.diabetes-app) python;
    n8n = self.nixosConfigurations.inari.config.services.n8n.package;
    script = name: argument: let
      source = testSource (
        [(../tests + "/${name}.py")]
        ++ pkgs.lib.optional (name != "n8n-webuntis") ../hosts/nixos/inari/services/diabetes
        ++ pkgs.lib.optional (name == "n8n-diabetes") ../hosts/nixos/inari/services/n8n/workflows/diabetes-weekly.json
        ++ pkgs.lib.optional (name == "n8n-webuntis") ../hosts/nixos/inari/services/n8n/workflows/webuntis-radicale.json
      );
    in
      pkgs.runCommand name {
        # Without a font, text has no size and Playwright calls it invisible.
        FONTCONFIG_FILE = pkgs.makeFontsConf {fontDirectories = [pkgs.dejavu_fonts];};
      } ''
        export HOME=$TMPDIR PYTHONDONTWRITEBYTECODE=1 MPLCONFIGDIR=$TMPDIR/matplotlib
        ${python}/bin/python ${source}/tests/${name}.py ${argument}
        touch $out
      '';
  in {
    glooko-browser = script "glooko-browser" "${pkgs.chromium}/bin/chromium";
    glooko-download = script "glooko-download" "${pkgs.chromium}/bin/chromium";
    n8n-diabetes = script "n8n-diabetes" "${n8n}/bin/n8n";
    n8n-webuntis = script "n8n-webuntis" "${n8n}/bin/n8n";
  })
  // {
    backup-monitoring = import ../tests/backup-monitoring.nix {
      inherit pkgs;
      rules = self.nixosConfigurations.inari.config.services.grafana.provision.alerting.rules.settings;
    };
    actual-bridge = import ../tests/actual-bridge.nix {
      inherit pkgs;
      config = self.nixosConfigurations.inari.config;
    };
    recovery = import ../tests/recovery.nix {
      inherit pkgs;
      config = self.nixosConfigurations.inari.config;
    };
    app-state-zfs = import ../tests/app-state-zfs.nix {
      inherit pkgs;
      config = self.nixosConfigurations.inari.config;
    };
    # Service unit tests live beside their modules and are exposed through
    # system.build so they build against the same python the service runs.
    news-briefing = self.nixosConfigurations.inari.config.system.build.news-briefing-tests;
    diabetes = myPkgs.diabetes-app.tests.unit;
    proton-mail-sorter = self.nixosConfigurations.inari.config.system.build.proton-mail-sorter-tests;
    dns-zones = dnsPackages.octodns-zones;
    # docs/options.md is generated by `just docs`; fail when it is stale.
    options-doc = pkgs.runCommand "options-doc-current" {} ''
      if ! diff -u ${../docs/options.md} ${optionsDoc} > diff; then
        echo "docs/options.md is out of date; run 'just docs'" >&2
        head -40 diff >&2
        exit 1
      fi
      touch $out
    '';
    dns-sync = dnsPackages.octodns-sync;
  }
