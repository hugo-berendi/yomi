{
  config,
  inputs,
  lib,
  pkgs,
  ...
}: let
  cfg = config.services.hermes-agent;
  proxyUrl = "http://127.0.0.1:${toString config.yomi.ports.cliproxyapi}";
  pluginId = "claude-subscription-directsdk-experimental";
  source = pkgs.fetchFromGitHub {
    owner = "NousResearch";
    repo = "hermes-official-plugins";
    rev = "3324bf63c7ac534128c842f2bfbe1d24f73fa8db";
    hash = "sha256-xvhR5uEcZK+qyshlFrYg59YLFLYli+zkB3FdGGzjrV0=";
  };
  # Entry-point discovery avoids Hermes' filesystem snapshot loader, which
  # cannot rename copies that retain the Nix store's read-only directory mode.
  plugin = cfg.package.python.pkgs.buildPythonPackage {
    pname = "hermes-plugin-claude-subscription-directsdk";
    version = "0.5.0";
    pyproject = true;
    src = "${source}/claude-subscription-directsdk";
    build-system = [cfg.package.python.pkgs.setuptools];
    postPatch = ''
      cat >> pyproject.toml <<'EOF'
      [build-system]
      requires = ["setuptools"]
      build-backend = "setuptools.build_meta"
      [project.entry-points."hermes_agent.plugins"]
      claude-subscription-directsdk-experimental = "hermes_claude_directsdk"
      [tool.setuptools]
      packages = ["hermes_claude_directsdk"]
      package-dir = {hermes_claude_directsdk = "."}
      [tool.setuptools.package-data]
      hermes_claude_directsdk = ["plugin.yaml"]
      EOF
    '';
    doCheck = false;
  };
  claudeCode = import ../../../../../home/features/cli/ai/claude-code-package.nix {inherit inputs pkgs;};
  # The plugin supplies its admission relay URL. Keep it; only its upstream
  # points at CLIProxyAPI, which chooses from the pilot's subscription logins.
  claude = pkgs.writeShellScriptBin "claude" ''
    set -eu
    export ANTHROPIC_AUTH_TOKEN="$(<${config.sops.templates.hermes-claude-proxy-key.path})"
    export ANTHROPIC_BASE_URL="''${ANTHROPIC_BASE_URL:-${proxyUrl}}"
    exec ${lib.getExe claudeCode} "$@"
  '';
in {
  sops.templates.hermes-claude-proxy-key = {
    owner = cfg.user;
    mode = "0400";
    content = config.sops.placeholder.cliproxyapi_api_key;
  };
  sops.templates."hermes.env".content = ''
    CLIPROXYAPI_API_KEY=${config.sops.placeholder.cliproxyapi_api_key}
  '';

  services.hermes-agent = {
    extraPackages = [claude];
    extraPythonPackages = [plugin];
    environment.CLAUDE_SUBSCRIPTION_DIRECTSDK_COMMAND = lib.getExe claude;
    settings = {
      model = {
        provider = "cliproxyapi";
        default = "gpt-6.3-astra";
      };
      providers.cliproxyapi = {
        base_url = "${proxyUrl}/v1";
        key_env = "CLIPROXYAPI_API_KEY";
        api_mode = "codex_responses";
      };
      # The settings type replaces lists instead of joining them, so every
      # opt-in plugin is listed here: ciel comes from workflows.nix,
      # hermes-mobile-app-connector from mobile.nix.
      plugins.enabled = [pluginId "ciel" "hermes-mobile-app-connector"];
      plugins.entries.${pluginId} = {
        enabled = true;
        settings.upstream_url = proxyUrl;
      };
      model_aliases = {
        codex = {
          model = "gpt-6.2-sol";
          provider = "cliproxyapi";
        };
        claude = {
          model = "claude-opus-5-5";
          provider = pluginId;
        };
      };
    };
  };
}
