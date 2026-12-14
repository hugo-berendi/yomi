{
  pkgs,
  config,
}: let
  cfg = config.services.hermes-agent;
  runtime = cfg.package.override {inherit (cfg) extraPythonPackages;};
  settings = pkgs.writeText "hermes-runtime-settings.json" (builtins.toJSON cfg.settings);
in
  pkgs.runCommand "hermes-runtime-checks" {
    nativeBuildInputs = cfg.extraPackages;
    PYTHONPATH = pkgs.lib.makeSearchPath cfg.package.python.sitePackages cfg.extraPythonPackages;
    HERMES_SHARED_SKILLS_SOURCE = config.home-manager.users.${config.yomi.pilot.name}.skills.source;
    HERMES_BUNDLED_SKILLS = "${runtime}/share/hermes-agent/skills";
    HERMES_BUNDLED_LOCALES = "${runtime}/share/hermes-agent/locales";
  } ''
    ${runtime.hermesVenv}/bin/python3 ${./hermes_runtime.py} ${settings}
    HOME="$TMPDIR" HERMES_HOME="$TMPDIR" HERMES_MANAGED=true \
      ${runtime.hermesVenv}/bin/python3 ${./hermes-matrix-declutter.py}
    touch "$out"
  ''
