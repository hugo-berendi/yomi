# The Lagebild's areas and what decides their light. Prometheus records each
# area as yomi:area_status{area="..."} (0 fine, 1 attention, 2 fault), which
# the Lagebild shows and the daily report reads.
#
# Each check yields 0, 1 or 2, or nothing when it has no data. An area takes
# its worst check; the distinct "check" label keeps "or" from dropping checks
# with equal (empty) label sets.
lib: let
  worst = checks: "max(${lib.concatStringsSep " or " (lib.imap0 (i: check: ''label_replace(${check}, "check", "${toString i}", "", "")'') checks)})";
  areas = [
    {
      area = "power";
      title = "Strom";
      description = "Störung: läuft auf Akku oder die USV meldet nichts. Achtung: Akku tauschen oder Restlaufzeit unter 5 Minuten.";
      checks = [
        ''max(network_ups_tools_ups_status{flag="OB"}) * 2''
        ''(absent(network_ups_tools_ups_status{flag="OL"}) * 2)''
        ''max(network_ups_tools_ups_status{flag="RB"})''
        "max(network_ups_tools_battery_runtime < bool 300)"
      ];
    }
    {
      area = "storage";
      title = "Speicher";
      description = "Störung: Pool nicht ONLINE, Pool über 90 % oder SMART-Fehler. Achtung: Pool über 80 %, voll in unter 30 Tagen oder Platte über 55 °C.";
      checks = [
        "(max(zfs_pool_health) > bool 0) * 2"
        "(max(yomi_zfs_pool_capacity_percent) >= bool 90) * 2"
        "(min(smartctl_device_smart_status) < bool 1) * 2"
        "max(yomi_zfs_pool_capacity_percent) >= bool 80"
        "min(yomi:zfs_pool_days_until_full) < bool 30"
        ''max(smartctl_device_temperature{temperature_type="current"}) > bool 55''
      ];
    }
    {
      area = "backups";
      title = "Backups";
      description = "Störung: eine Sicherung von inari (data, state, offsite) ist älter als 30 Stunden. Achtung: amaterasu seit über 7 Tagen nicht gesichert.";
      checks = [
        ''(max(time() - yomi_restic_last_success_timestamp_seconds{host="inari", backup=~"data|state|offsite"}) > bool 108000) * 2''
        ''max(time() - max by (backup) (last_over_time(yomi_restic_last_success_timestamp_seconds{host="amaterasu"}[8d]))) > bool 604800''
      ];
    }
    {
      area = "services";
      title = "Dienste";
      description = "Störung: drei oder mehr Endpunkte in Gatus nicht erreichbar. Achtung: ein Endpunkt aus, eine systemd-Unit fehlgeschlagen oder ein Exporter nicht erreichbar.";
      checks = [
        "(count(gatus_results_endpoint_success == 0) >= bool 3) * 2"
        "count(gatus_results_endpoint_success == 0) >= bool 1"
        ''count(systemd_unit_state{state="failed"} == 1) >= bool 1''
        "max(up == bool 0)"
      ];
    }
    {
      area = "network";
      title = "Netz";
      description = "Störung: Fritzbox verliert Pakete (LAN) oder Quad9 und Cloudflare sind beide weg (Internet). Achtung: Paketverlust ins Internet, Latenz über 100 ms, DNS langsam oder DNS-Statistik veraltet.";
      checks = [
        ''(max(yomi:network_loss_ratio{target="fritzbox"}) > bool 0.05) * 2''
        ''(min(yomi:network_loss_ratio{target=~"quad9|cloudflare"}) > bool 0.5) * 2''
        ''max(yomi:network_loss_ratio{target!="fritzbox"}) > bool 0.02''
        ''max(yomi:network_latency_seconds{target=~"quad9|cloudflare"}) > bool 0.1''
        "max(yomi_adguard_processing_seconds) > bool 0.2"
        "(time() - max(yomi_adguard_last_success_timestamp_seconds)) > bool 600"
      ];
    }
    {
      area = "hosts";
      title = "Hosts";
      description = "Störung: inari unter 5 % freiem RAM oder ebisu nicht erreichbar. Achtung: unter 10 % freiem RAM, Prozesse warten auf Speicher oder ein Sensor über 85 °C.";
      checks = [
        "(min(node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes) < bool 0.05) * 2"
        ''(min(gatus_results_endpoint_success{group="Infrastructure",name="ebisu"}) == bool 0) * 2''
        "min(node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes) < bool 0.1"
        "max(rate(node_pressure_memory_waiting_seconds_total[5m])) > bool 0.1"
        "max(node_hwmon_temp_celsius) > bool 85"
      ];
    }
  ];
in {
  inherit areas;
  rules = {
    groups = [
      {
        name = "situation";
        rules =
          map (a: {
            record = "yomi:area_status";
            expr = worst a.checks;
            labels.area = a.area;
          })
          areas;
      }
    ];
  };
}
