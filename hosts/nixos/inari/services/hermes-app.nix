{
  config,
  lib,
  pkgs,
  ...
}: let
  app = config.yomi.web.at.hermes-app;
  upstream = "http://127.0.0.1:${toString config.yomi.ports.hermes-api}";
  # Replace this root with the web app's flake package when it is available.
  files = pkgs.writeTextDir "index.html" ''
    <!doctype html>
    <html lang="en">
      <meta charset="utf-8">
      <title>Hermes</title>
      <p>The Hermes web app is not installed yet.</p>
    </html>
  '';
  authFile = "hermes-app-authorization.conf";
  # Hermes-generated IDs fit in one unescaped path segment.
  id = "[A-Za-z0-9._~-]+";
in {
  yomi.web.at.hermes-app = {
    transport = "nginx";
    authentication = "proxy";
    # Keep DNS, TLS and Pocket ID in yomi.web.at, which requires a port.
    # The vhost below replaces its generated catch-all proxy with static files.
    port = config.yomi.ports.hermes-api;
  };

  sops.templates.${authFile} = {
    owner = config.services.nginx.user;
    mode = "0400";
    reloadUnits = ["nginx.service"];
    content = ''
      set $hermes_app_key "${config.sops.placeholder.hermes_api_server_key}";
    '';
  };

  services.nginx = {
    # Check the original request path because proxy_pass forwards it as sent.
    # End each match at the start of the query string or the end of the URI.
    appendHttpConfig = ''
      map "$request_method:$request_uri" $hermes_app_allowed {
        default 0;
        ~^GET:/(v1/(models|skills)|api/(sessions|jobs|model/options))([?]|$) 1;
        ~^GET:/api/sessions/${id}/messages([?]|$) 1;
        ~^DELETE:/api/sessions/${id}([?]|$) 1;
        ~^POST:/(api/sessions|v1/responses)([?]|$) 1;
        ~^POST:/api/sessions/${id}/chat/stream([?]|$) 1;
        ~^POST:/v1/runs/${id}/(stop|approval)([?]|$) 1;
      }
    '';
    virtualHosts.${app.host} = {
      root = "${files}";
      locations = {
        "/" = {
          proxyPass = lib.mkForce null;
          proxyWebsockets = lib.mkForce false;
          tryFiles = "$uri /index.html";
          extraConfig = ''
            if ($request_method !~ ^(GET|HEAD)$) { return 405; }
          '';
        };
        "~ ^/(api|v1)(/|$)" = {
          # try_files runs after auth_request and preserves the method when
          # jumping to a named location. Only page loads redirect to sign-in.
          tryFiles = ''"" @hermes_app_api'';
          extraConfig = ''
            error_page 401 = @hermes_app_unauthorized;
          '';
        };
        "@hermes_app_unauthorized".return = "401";
        "@hermes_app_api".extraConfig = ''
          if ($hermes_app_allowed = 0) { return 404; }
          set $hermes_app_origin $http_origin;
          if ($request_method = GET) { set $hermes_app_origin "${app.url}"; }
          if ($hermes_app_origin != "${app.url}") { return 403; }

          # Gixy skips the absent include in the build sandbox. nginx -t at
          # service start requires the file; an empty key also fails closed.
          set $hermes_app_key "";
          include ${config.sops.templates.${authFile}.path};
          if ($hermes_app_key = "") { return 503; }

          # Hermes rejects browser origins by default. nginx already checks
          # writes, and the browser calls this same-origin endpoint.
          proxy_set_header Origin "";
          proxy_set_header Cookie "";
          proxy_set_header Authorization "Bearer $hermes_app_key";
          proxy_http_version 1.1;
          proxy_set_header Connection "";
          proxy_buffering off;
          proxy_read_timeout 1h;
          gzip off;
          proxy_pass ${upstream};
        '';
      };
    };
  };
}
