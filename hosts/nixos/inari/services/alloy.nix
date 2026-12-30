{config, ...}: {
  # {{{ Service
  # Ships the systemd journal (all units) to Loki so logs are actually
  # queryable from Grafana instead of only living in `journalctl`.
  # promtail is end-of-life upstream; Grafana Alloy is its replacement.
  services.alloy.enable = true;

  environment.etc."alloy/config.alloy".text = ''
    loki.relabel "journal" {
      forward_to = []

      rule {
        source_labels = ["__journal__systemd_unit"]
        target_label  = "unit"
      }

      // Every SSH login and Nix client gets its own unit, and Loki stores each
      // label value as a separate stream. T3 Code polls its Git remotes over
      // SSH, which made 495,000 streams in the week to 2026-12-30, stored in
      // chunks of about 1 KB. The journal itself keeps the full unit name.
      rule {
        source_labels = ["unit"]
        regex         = "(session-|nix-daemon@).+(\\.scope|\\.service)"
        target_label  = "unit"
        replacement   = "$1$2"
      }

      rule {
        source_labels = ["__journal_priority_keyword"]
        target_label  = "level"
      }
    }

    loki.source.journal "read" {
      forward_to    = [loki.write.default.receiver]
      relabel_rules = loki.relabel.journal.rules
      labels = {
        job  = "systemd-journal",
        host = "inari",
      }
    }

    loki.write "default" {
      endpoint {
        url = "http://127.0.0.1:${toString config.yomi.ports.loki}/loki/api/v1/push"
      }
    }
  '';
  # }}}
}
