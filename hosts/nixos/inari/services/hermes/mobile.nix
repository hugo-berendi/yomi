# Hermes Mobile: push notifications and device access for the mobile apps.
# Hermes installs this catalog default at runtime, which
# security.allow_lazy_installs = false (default.nix) forbids, so the app
# reported the connector as not installed. It is pinned here instead, at the
# sha of plugin-catalog/hermes-mobile-app-connector.yaml in the hermes-agent
# input; move both together. Its one dependency, cryptography>=50,<51, is
# already in Hermes' sealed venv.
{
  lib,
  pkgs,
  ...
}: let
  name = "hermes-mobile-app-connector";
  src = pkgs.fetchFromGitHub {
    owner = "NousResearch";
    repo = "hermes-official-plugins";
    rev = "b9edfe2e231aa896917703dc7c968cf51a7ac322";
    hash = "sha256-ZLeG7vCARJj4WED2fgToGDdSEQ38zdMjXG7BaJ1vnAg=";
  };
  plugin = pkgs.runCommand name {} ''
    cp -r --no-preserve=mode ${src}/${name} $out
    rm -r $out/tests
  '';
in {
  # Enabled in models.nix, which holds the whole plugins.enabled list.
  services.hermes-agent.extraPlugins = [plugin];
  # Hermes imports plugins at start, and activation only swaps the symlink.
  systemd.services = lib.genAttrs ["hermes-agent" "hermes-backend"] (_: {
    restartTriggers = [plugin];
  });
}
