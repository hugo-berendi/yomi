{
  config,
  lib,
  pkgs,
  ...
}: let
  port = config.yomi.ports.obsidian-sync;
  vaultRoot = "/raid5pool/data/obsidian";
  vault = "${vaultRoot}/wiki";
  cfg = config.services.hermes-agent;
  seeds = {
    "SCHEMA.md" = pkgs.writeText "wiki-schema.md" ''
      # Wiki-Konventionen

      Gemeinsames Wiki für Hugo und Ciel. Obsidian und Hermes bearbeiten
      dieselben Markdown-Dateien. Verknüpfungen verwenden [[Wikilinks]].

      - index.md ist der Einstieg; log.md hält wesentliche Änderungen fest.
      - raw/ enthält unveränderte Quellen und Anhänge.
      - pages/ enthält Wissen, Personen, Projekte und Ciels Arbeitsnotizen.
      - Quellen und Datum bei überprüfbaren Aussagen angeben.
      - Vermutungen kennzeichnen; Hugos eigene Texte gezielt ergänzen.
      - Keine Passwörter, API-Schlüssel oder Anmeldetoken ablegen.
    '';
    "index.md" = pkgs.writeText "wiki-index.md" ''
      # Hugo und Ciels Wiki

      Gemeinsames Wissen, Projekte und Arbeitsnotizen.

      ## Hugo

      ## Projekte

      ## Ciel

      ## Quellen
    '';
    "log.md" = pkgs.writeText "wiki-log.md" ''
      # Änderungen am Wiki
    '';
  };
in {
  yomi.ports.obsidian-sync = 8524;
  yomi.web.at.obsidian-sync = {
    transport = "nginx";
    authentication = "application";
    clientMaxBodySize = "100m";
  };

  yomi.restic.offsite.paths = [vault];

  sops.secrets.obsidian_sync_htpasswd = {
    sopsFile = ./secrets.yaml;
    owner = "obsidian-sync";
    restartUnits = ["obsidian-sync.service"];
  };

  users.groups.obsidian-wiki = {};
  users.users.obsidian-sync = {
    isSystemUser = true;
    group = "obsidian-wiki";
  };
  users.users.${cfg.user}.extraGroups = ["obsidian-wiki"];

  systemd.tmpfiles.rules =
    [
      "d /raid5pool/data/obsidian 2770 obsidian-sync obsidian-wiki - -"
      "d ${vault} 2770 obsidian-sync obsidian-wiki - -"
      "d ${vault}/raw 2770 obsidian-sync obsidian-wiki - -"
      "d ${vault}/pages 2770 obsidian-sync obsidian-wiki - -"
    ]
    ++ lib.mapAttrsToList (name: source: "C ${vault}/${name} 0660 obsidian-sync obsidian-wiki - ${source}") seeds;

  systemd.services =
    {
      obsidian-sync = {
        description = "Obsidian Wiki WebDAV sync endpoint";
        wantedBy = ["multi-user.target"];
        after = ["network.target"];
        unitConfig.RequiresMountsFor = [vault];
        restartTriggers = [(lib.getExe pkgs.rclone)];
        serviceConfig = {
          Type = "simple";
          User = "obsidian-sync";
          Group = "obsidian-wiki";
          UMask = "0007";
          # Hermes edits the backing files directly; cached sizes truncate reads.
          ExecStart = "${lib.getExe pkgs.rclone} serve webdav --dir-cache-time 0s --addr 127.0.0.1:${toString port} --htpasswd ${config.sops.secrets.obsidian_sync_htpasswd.path} ${vaultRoot}";
          Restart = "on-failure";
          ProtectSystem = "strict";
          ProtectHome = true;
          PrivateTmp = true;
          PrivateDevices = true;
          NoNewPrivileges = true;
          ReadWritePaths = [vaultRoot];
        };
      };
    }
    // lib.genAttrs ["hermes-agent" "hermes-backend"] (_: {
      unitConfig.RequiresMountsFor = [vault];
      serviceConfig.ReadWritePaths = [vault];
    });
}
