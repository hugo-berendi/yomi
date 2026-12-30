{config, ...}: {
  # {{{ Ports
  yomi.ports = {
    flaresolverr = 8408;
  };
  # }}}
  virtualisation.oci-containers.containers.flaresolverr = {
    image = (import ../../images.nix).flaresolverr;
    autoStart = true;
    ports = [
      "127.0.0.1:${toString config.yomi.ports.flaresolverr}:8191"
    ];
    extraOptions = [
      # Chromium retains named sessions between requests and writes its
      # profile in /tmp with --disable-dev-shm-usage.
      "--tmpfs=/tmp:rw,nosuid,nodev,size=512m,mode=1777"
      "--cpus=1"
    ];
    environment = {
      LOG_LEVEL = "info";
      LOG_HTML = "false";
      CAPTCHA_SOLVER = "hcaptcha-solver";
      TZ = config.time.timeZone;
    };
  };
}
