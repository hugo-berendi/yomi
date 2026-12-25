{pkgs, ...}: {
  services.forgejo = {
    enable = true;
    package = pkgs.forgejo-lts;
    stateDir = "/persist/state/var/lib/forgejo";
    settings = {
      service.DISABLE_REGISTRATION = true;
      server.ROOT_URL = "https://git.example.org";
    };
  };
}
