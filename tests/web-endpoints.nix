{
  pkgs,
  configuration,
}: let
  inherit (pkgs) lib;
  extend = module: (configuration.extendModules {modules = [module];}).config;
  valid = c: lib.all (a: a.assertion) c.assertions;
  rejects = c: reason: lib.any (a: !a.assertion && lib.hasInfix reason a.message) c.assertions;
  fixture = transport: {
    port = 19250;
    inherit transport;
    authentication = "application";
  };
  nginx = extend {yomi.web.at.web-fixture = fixture "nginx";};
  pangolin = extend {yomi.web.at.web-fixture = fixture "pangolin";};
  missingGatewayAuth = extend {yomi.web.at.web-fixture = fixture "nginx" // {authentication = "gateway";};};
  live = configuration.config;
  expectedGatewayDns = subdomain: let
    records = lib.filter (record: record.at == subdomain && record.zone == live.yomi.expose.domain) live.yomi.dns.records;
  in
    map (record: record.value) records
    == ["${live.yomi.expose.publicHost}."]
    && lib.all (record: !record.enableCloudflareProxy) records;
  stagedEndpoint = fixture "nginx" // {stagePangolin = true;};
  monitoredUrls = name:
    map (endpoint: endpoint.url) (lib.filter (endpoint: endpoint.name == name && endpoint.group == "Services") live.services.gatus.settings.endpoints);
  staged = extend {yomi.web.at.web-fixture = stagedEndpoint;};
  preview = extend {
    yomi.web.at.web-fixture = stagedEndpoint;
    yomi.expose.enable = lib.mkForce false;
  };
  disabled = extend {yomi.web.at.web-fixture = fixture "pangolin" // {enable = false;};};
  # authentication = "proxy": nginx asks oauth2-proxy first; Pangolin cannot.
  proxied = extend {yomi.web.at.web-fixture = fixture "nginx" // {authentication = "proxy";};};
  proxiedOverPangolin = extend {yomi.web.at.web-fixture = fixture "pangolin" // {authentication = "proxy";};};
  signsIn = c: name: lib.hasInfix "auth_request /oauth2/auth;" (c.services.nginx.virtualHosts.${c.yomi.web.at.${name}.host}.extraConfig or "");
  skipsSignIn = vhost: path: lib.hasInfix "auth_request off;" (vhost.locations.${path}.extraConfig or "");
  beszel = live.services.nginx.virtualHosts.${live.yomi.web.at.monitoring.host};
  checks = [
    (live.yomi.web.at.paperless.authentication
      == "application"
      && !(live.services.paperless.settings ? PAPERLESS_AUTO_LOGIN_USERNAME))
    (!(live.yomi.web.at ? loki)
      && live.services.loki.configuration.server.http_listen_address == "127.0.0.1")
    (signsIn live "code")
    (valid nginx && nginx.yomi.nginx.at.web-fixture.port == 19250 && !(nginx.yomi.expose.at ? web-fixture))
    (valid pangolin && pangolin.yomi.expose.at.web-fixture.port == 19250 && !(pangolin.yomi.nginx.at ? web-fixture))
    (rejects missingGatewayAuth "gateway authentication requires the Pangolin transport")
    (valid staged
      && !(staged.yomi.expose.blueprint.public-resources ? inari-web-web-fixture)
      && preview.yomi.expose.blueprint.public-resources ? inari-web-web-fixture)
    (live.services.pocket-id.settings.APP_URL
      == "https://auth.hugo-berendi.de"
      && !live.yomi.expose.at.pocket-id.sso
      && !live.services.cloudflared.enable
      && expectedGatewayDns "auth")
    (!live.yomi.expose.at.media.sso
      && expectedGatewayDns "media")
    (lib.all (name:
      !live.yomi.expose.at.${name}.sso
      && expectedGatewayDns name) ["audiobookshelf" "request-media" "bin" "ntfy" "immich-share" "cloud" "office"])
    (monitoredUrls "jellyseerr" == ["https://request-media.hugo-berendi.de"])
    (monitoredUrls "microbin" == ["https://bin.hugo-berendi.de"])
    (monitoredUrls "searxng" == ["https://search.hugo-berendi.de"])
    (monitoredUrls "nextcloud"
      == ["https://cloud.hugo-berendi.de"]
      && live.services.nextcloud.hostName == "cloud.hugo-berendi.de"
      && live.services.collabora-online.settings.server_name == "office.hugo-berendi.de")
    (monitoredUrls "immich-share"
      == ["https://immich-share.hugo-berendi.de"]
      && live.services.immich.settings.server.externalDomain == "https://immich-share.hugo-berendi.de"
      && !(live.yomi.expose.at ? immich))
    (!(disabled.yomi.expose.at ? web-fixture))
    (valid proxied && signsIn proxied "web-fixture" && !signsIn nginx "web-fixture")
    (rejects proxiedOverPangolin "needs the nginx transport")
    # The retired API must have no listener configuration, endpoint or key.
    (!(live.yomi.ports ? hermes-api)
      && !(live.yomi.web.at ? hermes-api)
      && !(live.sops.templates ? "hermes-app-authorization.conf")
      && !(live.sops.secrets ? hermes_api_server_key)
      && !lib.hasInfix "API_SERVER_" live.sops.templates."hermes.env".content)
    (live.yomi.web.at.hermes-app.authentication
      == "application"
      && !signsIn live "hermes-app"
      && live.services.hermes-agent.settings.webapp.enabled
      && live.services.hermes-agent.settings.webapp.host == "127.0.0.1"
      && live.services.hermes-agent.settings.webapp.port == live.yomi.ports.hermes-app
      && live.services.hermes-agent.settings.webapp.public_url == live.yomi.web.at.hermes-app.url
      && live.services.nginx.virtualHosts.${live.yomi.web.at.hermes-app.host}.locations."/".proxyPass == "http://localhost:${toString live.yomi.ports.hermes-app}")
    # Native Hermes clients need application sessions, not oauth2-proxy cookies.
    (live.yomi.web.at.hermes.authentication
      == "application"
      && !signsIn live "hermes"
      && live.services.hermes-agent.backend.host == "127.0.0.1"
      && live.services.hermes-agent.settings.dashboard.public_url == live.yomi.web.at.hermes.url
      && live.services.hermes-agent.settings.dashboard.oauth.provider == "self-hosted"
      && live.services.hermes-agent.settings.dashboard.oauth.self_hosted.issuer == live.yomi.web.at.pocket-id.url
      && live.services.hermes-agent.settings.dashboard.oauth.self_hosted.client_id != ""
      && lib.hasInfix "offline_access" live.services.hermes-agent.settings.dashboard.oauth.self_hosted.scopes
      && live.services.nginx.virtualHosts.${live.yomi.web.at.hermes.host}.locations."/".recommendedProxySettings)
    # Beszel: the hub behind the sign-in, its agents and health check past it.
    (signsIn live "monitoring"
      && !skipsSignIn beszel "/"
      && lib.all (skipsSignIn beszel) ["= /api/beszel/agent-connect" "= /api/health" "/oauth2/" "= /oauth2/auth"])
  ];
in
  assert lib.assertMsg (valid live) "Inari baseline failed an assertion. Check nixos-inari before running endpoint fixtures.";
  assert lib.all (result: result) checks;
    pkgs.writeText "web-endpoint-checks" "Passed transport selection, explicit auth, proxy sign-in, staged activation and gateway DNS checks."
