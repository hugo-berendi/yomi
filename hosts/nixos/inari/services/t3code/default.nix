{
  config,
  pkgs,
  inputs,
  upkgs,
  ...
}: let
  pilot = config.yomi.pilot.name;
  port = config.yomi.ports.t3code;
  # Forge CLIs t3code's Forgejo/Gitea integration looks for. tea needs 0.16+, stable has 0.14.
  forgeClis = [upkgs.forgejo-cli upkgs.tea];
  package = import ../../../../../pkgs/t3code-tools.nix {inherit pkgs inputs;};
in {
  # {{{ Ports
  yomi.ports = {
    t3code = 8501;
  };
  # }}}
  imports = [inputs.t3code-nix.nixosModules.default ./android.nix ./vm ./repair.nix ./custom-frontend.nix];
  services.t3code = {
    enable = true;
    user = pilot;
    inherit port;
    providerPackages = package.providers;
    extraPackages = [package] ++ forgeClis;
    memory.enable = true;
    oidc = {
      enable = true;
      issuer = config.yomi.web.at.pocket-id.url;
      origin = config.yomi.web.at.t3code.url;
      # Pocket ID restricts this client to the t3code group.
      clientId = "2db66a5a-664a-4938-a2d1-15815ec7c1d2";
      clientSecretFile = config.sops.secrets.t3code_oidc_client_secret.path;
    };
  };
  sops.secrets.t3code_oidc_client_secret = {
    sopsFile = ../../secrets.yaml;
    owner = pilot;
  };
  yomi.t3codeVm = {
    enable = true;
    toolingPackage = package;
    providerInstances = {
      codex = {
        driver = "codex";
        enabled = true;
      };
      claudeAgent = {
        driver = "claudeAgent";
        enabled = true;
      };
      opencode = {
        driver = "opencode";
        enabled = true;
        config.binaryPath = "/opt/t3code-tools/bin/opencode2";
      };
      acpRegistry_copilot = {
        driver = "acpRegistry";
        enabled = true;
        config = {
          source = "local";
          commandPath = "/opt/t3code-tools/bin/copilot";
          commandArgs = ["--acp"];
        };
      };
    };
  };
  # T3 Code signs users in through Pocket ID (services.t3code.oidc).
  yomi.web.at.t3code = {
    transport = "nginx";
    authentication = "application";
    homepage = {
      group = "Tooling";
      name = "T3 Code";
      icon = "mdi-code-braces";
      description = "Coding agent workspace";
    };
  };

  home-manager.users.${pilot} = {config, ...}: {
    home.packages = [package] ++ forgeClis;

    yomi.persistence.at.state.apps.t3code.directories = [
      "${config.home.homeDirectory}/.t3"
      "${config.home.homeDirectory}/.local/state/t3code-vm"
    ];
  };
}
