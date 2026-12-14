{
  pkgs,
  osConfig,
  lib,
  ...
}: {
  # {{{ Imports
  imports = [
    ./mcp.nix
    ./opencode
    ./claude-code.nix
    ./codex.nix
    ./efficient-agents.nix
    ./skills.nix
    ./instructions.nix
  ];
  # }}}
  # {{{ Packages
  home.packages = [
    pkgs.nodejs
    pkgs.nix
    pkgs.bash
  ];
  # }}}
  # {{{ Secrets
  sops.secrets = lib.mkIf (osConfig.yomi.fleetSecrets.enable && builtins.pathExists ./secrets.yaml) {
    SEARXNG_URL = {
      sopsFile = ./secrets.yaml;
    };
    EXA_API_KEY = {
      sopsFile = ./secrets.yaml;
    };
    IMMICH_API_KEY = {
      sopsFile = ./secrets.yaml;
    };
  };
  # }}}
}
