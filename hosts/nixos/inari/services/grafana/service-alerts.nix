# Outages Gatus sees. Gatus only measures; it has no notifications of its own,
# so an outage is decided here, like every other alert.
{
  config,
  lib,
  ...
}: let
  # Probes that leave the house fail together while the way out or ebisu is
  # down. network-quality reports that one fault instead.
  remote = map (e: e.monitor.name) (lib.filter (e: e.enable && e.monitor.enable) (lib.optionals config.yomi.expose.enable (lib.attrValues config.yomi.expose.at)));
  uplinkFault = ''
    (max(max_over_time(yomi:network_loss_ratio{target="fritzbox"}[15m])) > 0.05
    or min(max_over_time(yomi:network_loss_ratio{target=~"quad9|cloudflare"}[15m])) > 0.5
    or min(min_over_time(gatus_results_endpoint_success{group="Infrastructure",name="ebisu"}[15m])) == 0)'';
  # max: pocket-id is probed directly and through ebisu; it is down when both
  # fail.
  down = selector: "(max by (name) (max_over_time(gatus_results_endpoint_success{${selector}}[2m])) == bool 0)";
  # AdGuard answers DNS for the whole house.
  urgent = "adguard";
in {
  services.grafana.provision.alerting.rules.settings.groups = [
    {
      orgId = 1;
      name = "inari-services";
      folder = "Alerts";
      interval = "1m";
      rules = map (rule:
        import ../../lib/grafana-alert.nix ({
            title = "Service down";
            # "$$" is Grafana's escape for "$" in provisioned labels.
            service = "{{ $$labels.name }}";
            summary = "{{ $labels.name }} has not answered for several minutes. See the status page, then its journal.";
            # A service that comes and goes is one incident.
            keepFiringFor = "15m";
          }
          // rule)) [
        {
          uid = "inari-service-down";
          expr = ''
            ${down ''name!~"ebisu|${lib.concatStringsSep "|" ([urgent] ++ remote)}"''}
            or (${down ''name=~"${lib.concatStringsSep "|" remote}"''} unless on () ${uplinkFault})'';
          # Nightly updates and backups restart services for a few minutes.
          for = "10m";
          severity = "warning";
        }
        {
          uid = "inari-service-down-urgent";
          expr = down ''name="${urgent}"'';
          for = "3m";
          severity = "critical";
        }
      ];
    }
  ];
}
