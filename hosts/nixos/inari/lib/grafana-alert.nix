# One Grafana alert rule that fires when its Prometheus query returns a
# value above zero, so `x > bool threshold` expressions read as the
# condition. Use it inside a group in
# services.grafana.provision.alerting.rules.settings.groups.
#
# service (and host) let the alert router merge reports of one outage.
{
  uid,
  title,
  expr,
  for,
  severity,
  service,
  summary,
  # A query that returns nothing means "fine" for most rules here.
  noDataState ? "OK",
  # How long the rule stays firing after its condition clears, so a fault that
  # comes and goes is one incident instead of a push for each swing.
  keepFiringFor ? "0s",
}: {
  inherit uid title for noDataState keepFiringFor;
  condition = "C";
  data = [
    {
      refId = "A";
      relativeTimeRange = {
        from = 600;
        to = 0;
      };
      datasourceUid = "prometheus";
      model = {
        inherit expr;
        instant = true;
        refId = "A";
      };
    }
    {
      refId = "C";
      datasourceUid = "__expr__";
      model = {
        type = "threshold";
        expression = "A";
        conditions = [
          {
            evaluator = {
              type = "gt";
              params = [0];
            };
          }
        ];
        refId = "C";
      };
    }
  ];
  execErrState = "Alerting";
  labels = {inherit severity service;};
  annotations.summary = summary;
}
