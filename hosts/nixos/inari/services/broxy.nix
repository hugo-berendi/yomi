{
  inputs,
  lib,
  ...
}: {
  imports = [inputs.broxy.nixosModules.default ./_broxy];

  options.services.broxy.takeOver = lib.mkEnableOption ''
    production traffic and exclusive ownership of the subscription logins.
    Disable this to restore CLIProxyAPI and run Broxy on loopback only
  '';
}
