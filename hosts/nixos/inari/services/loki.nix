{
  config,
  lib,
  ...
}: {
  # {{{ Ports
  yomi.ports = {
    loki = 8431;
  };
  # }}}
  # {{{ Service
  services.loki = {
    enable = true;
    configuration = {
      server.http_listen_port = config.yomi.ports.loki;
      # Alloy, Grafana and the watchdog all run locally. Loki has no login.
      server.http_listen_address = "127.0.0.1";
      server.grpc_listen_address = "127.0.0.1";
      # The queriers return results to the frontend at the address it
      # advertises, which defaults to br0's. Nothing listens there since gRPC
      # is on loopback only, and every query then hangs until it times out
      # while /ready stays 200. common.instance_addr does not work here: a
      # common block moves the rings without a kvstore to Consul.
      frontend.address = "127.0.0.1";
      auth_enabled = false;

      ingester = {
        lifecycler = {
          address = "127.0.0.1";
          ring = {
            kvstore.store = "inmemory";
            replication_factor = 1;
          };
          final_sleep = "0s";
        };
        chunk_idle_period = "1h";
        max_chunk_age = "1h";
        chunk_target_size = 999999;
        chunk_retain_period = "30s";
      };

      schema_config = {
        configs = [
          {
            from = "2024-01-01";
            store = "tsdb";
            object_store = "filesystem";
            schema = "v13";
            index = {
              prefix = "index_";
              period = "24h";
            };
          }
        ];
      };

      storage_config = {
        tsdb_shipper = {
          active_index_directory = "/var/lib/loki/tsdb-index";
          cache_location = "/var/lib/loki/tsdb-cache";
        };
        filesystem.directory = "/var/lib/loki/chunks";
      };

      limits_config = {
        reject_old_samples = true;
        reject_old_samples_max_age = "168h";
        allow_structured_metadata = false;
        # 30 days, like Prometheus. Without it the chunks grow forever.
        retention_period = "720h";
      };

      # The compactor deletes what is past retention_period; table_manager's
      # retention does nothing with the tsdb shipper.
      compactor = {
        working_directory = "/var/lib/loki";
        compactor_ring.kvstore.store = "inmemory";
        retention_enabled = true;
        delete_request_store = "filesystem";
      };
    };
  };

  # }}}
  # {{{ Persistence
  yomi.persistence.at.state.apps.loki.directories = [
    {
      directory = config.services.loki.dataDir;
      user = "loki";
      group = "loki";
    }
  ];

  systemd.services.loki.serviceConfig = lib.mkMerge [
    {
      ProtectSystem = lib.mkForce "strict";
      PrivateDevices = true;
      PrivateMounts = true;
      ProtectClock = true;
      ProtectControlGroups = true;
      ProtectKernelLogs = true;
      ProtectKernelModules = true;
      ProtectKernelTunables = true;
      RestrictNamespaces = true;
      RestrictSUIDSGID = true;
      SystemCallArchitectures = "native";
    }
    {ReadWritePaths = [config.services.loki.dataDir];}
  ];
  # }}}
}
