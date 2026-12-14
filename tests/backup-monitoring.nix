{
  pkgs,
  rules,
}: let
  alerts = builtins.concatMap (group: group.rules) rules.groups;
  expression = uid: (builtins.head (builtins.filter (rule: rule.uid == uid) alerts)).data;
  query = uid: (builtins.head (expression uid)).model.expr;
  situation = import ../hosts/nixos/inari/services/grafana/situation-checks.nix pkgs.lib;
  dashboard = (pkgs.lib.findFirst (rule: rule.labels.area == "backups") null (builtins.head situation.rules.groups).rules).expr;
  dashboardTest = missing: expected: {
    name = "Backup dashboard with ${missing} missing";
    interval = "1h";
    input_series = builtins.concatMap (host:
      map (backup: {
        series = ''yomi_restic_last_success_timestamp_seconds{host="${host}",backup="${backup}"}'';
        values = "1+0x2";
      }) (builtins.filter (backup: "${host}/${backup}" != missing)
        (["data" "state"] ++ pkgs.lib.optional (host == "inari") "offsite"))) ["inari" "amaterasu"];
    promql_expr_test = [
      {
        expr = dashboard;
        eval_time = "1h";
        exp_samples = [
          {
            labels = "{}";
            value = expected;
          }
        ];
      }
    ];
  };
  testFile = pkgs.writeText "backup-alert-tests.json" (builtins.toJSON {
    evaluation_interval = "1h";
    tests = [
      (dashboardTest "nothing" 0)
      (dashboardTest "inari/state" 2)
      (dashboardTest "amaterasu/data" 1)
      {
        name = "The target-down check distinguishes healthy and down targets";
        interval = "1m";
        input_series = [
          {
            series = ''up{job="inari-system",instance="server"}'';
            values = "0";
          }
          {
            series = ''up{job="inari-system",instance="healthy"}'';
            values = "1";
          }
        ];
        promql_expr_test = [
          {
            expr = query "inari-target-down";
            eval_time = "0m";
            exp_samples = [
              {
                labels = ''{job="inari-system",instance="healthy"}'';
                value = 0;
              }
              {
                labels = ''{job="inari-system",instance="server"}'';
                value = 1;
              }
            ];
          }
        ];
      }
      {
        name = "A timer firing cannot refresh the last successful backup";
        interval = "1h";
        input_series = [
          {
            series = ''yomi_restic_last_success_timestamp_seconds{host="inari",backup="offsite"}'';
            values = "1+0x50";
          }
        ];
        promql_expr_test = [
          {
            expr = query "inari-offsite-stale";
            eval_time = "1h";
            exp_samples = [
              {
                labels = "{}";
                value = 0;
              }
            ];
          }
          {
            expr = query "inari-offsite-stale";
            eval_time = "31h";
            exp_samples = [
              {
                labels = "{}";
                value = 1;
              }
            ];
          }
        ];
      }
      {
        name = "Missing success metrics alert";
        interval = "1h";
        input_series = [];
        promql_expr_test = [
          {
            expr = query "inari-offsite-stale";
            eval_time = "1h";
            exp_samples = [
              {
                labels = ''{host="inari",backup="offsite"}'';
                value = 1;
              }
            ];
          }
        ];
      }
      {
        name = "A snapshot that covers far less than last week alerts; a new set does not";
        interval = "1h";
        input_series = [
          {
            series = ''yomi_restic_last_snapshot_bytes{host="inari",backup="data"}'';
            values = "1000x30 400x5";
          }
          {
            series = ''yomi_restic_last_snapshot_bytes{host="inari",backup="state"}'';
            values = "_x30 1000x5";
          }
          {
            series = ''yomi_restic_last_snapshot_bytes{host="amaterasu",backup="data"}'';
            values = "1000x30 600x5";
          }
        ];
        promql_expr_test = [
          {
            expr = query "backup-shrunk";
            eval_time = "29h";
            exp_samples = [
              {
                labels = ''{host="inari",backup="data"}'';
                value = 0;
              }
              {
                labels = ''{host="amaterasu",backup="data"}'';
                value = 0;
              }
            ];
          }
          {
            expr = query "backup-shrunk";
            eval_time = "33h";
            exp_samples = [
              {
                labels = ''{host="inari",backup="data"}'';
                value = 1;
              }
              {
                labels = ''{host="inari",backup="state"}'';
                value = 0;
              }
              {
                labels = ''{host="amaterasu",backup="data"}'';
                value = 0;
              }
            ];
          }
        ];
      }
      {
        name = "An offline laptop gets seven days, then alerts";
        interval = "1h";
        input_series = [
          {
            series = ''yomi_restic_last_success_timestamp_seconds{host="amaterasu",backup="data"}'';
            values = "1 stale _x192";
          }
        ];
        promql_expr_test = [
          {
            expr = query "amaterasu-data-stale";
            eval_time = "24h";
            exp_samples = [
              {
                labels = "{}";
                value = 0;
              }
            ];
          }
          {
            expr = query "amaterasu-data-stale";
            eval_time = "169h";
            exp_samples = [
              {
                labels = "{}";
                value = 1;
              }
            ];
          }
        ];
      }
    ];
  });
in
  pkgs.runCommand "backup-monitoring-tests" {nativeBuildInputs = [pkgs.prometheus.cli pkgs.nodejs];} ''
    promtool test rules ${testFile}
    node ${./backup-report.cjs} ${../hosts/nixos/inari/services/n8n/workflows/backup-storage.json}
    touch "$out"
  ''
