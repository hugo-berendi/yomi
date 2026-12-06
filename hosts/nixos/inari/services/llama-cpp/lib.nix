{lib}: {
  name,
  description,
  modelPath,
  package,
  args,
  # Resource limits and scheduling weights, merged into serviceConfig.
  limits,
  # Sandbox settings that differ per instance, merged over the shared ones.
  sandbox ? {},
}: let
  stateDir = "/var/lib/${name}";
in {
  users.users.${name} = {
    isSystemUser = true;
    group = name;
    home = stateDir;
    createHome = true;
  };
  users.groups.${name} = {};

  systemd.services.${name} = {
    inherit description;
    wantedBy = ["multi-user.target"];
    after = ["network-online.target"];
    wants = ["network-online.target"];

    serviceConfig =
      {
        Type = "simple";
        User = name;
        Group = name;
        WorkingDirectory = stateDir;
        Restart = "always";
        RestartSec = 5;
        TimeoutStartSec = "infinity";

        ExecStart = lib.escapeShellArgs ([
            (lib.getExe' package "llama-server")
            "--model"
            modelPath
          ]
          ++ args);

        NoNewPrivileges = true;
        PrivateDevices = true;
        PrivateMounts = true;
        PrivateTmp = true;
        ProtectClock = true;
        ProtectControlGroups = true;
        ProtectHome = true;
        ProtectKernelLogs = true;
        ProtectKernelModules = true;
        ProtectKernelTunables = true;
        ProtectSystem = "strict";
        RestrictNamespaces = true;
        RestrictSUIDSGID = true;
        SystemCallArchitectures = "native";
        ReadWritePaths = [stateDir];
      }
      // limits
      // sandbox;
  };

  yomi.persistence.at.state.apps.${name}.directories = [
    {
      directory = stateDir;
      user = name;
      group = name;
    }
  ];
}
