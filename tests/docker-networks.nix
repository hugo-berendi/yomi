{
  pkgs,
  config,
}: let
  networks = [
    "docker-network-pelican_default"
    "docker-network-changedetection_default"
    "wings-network"
  ];
  waitsForDocker = name: let
    unit = config.systemd.services.${name};
  in
    builtins.elem "docker.service" unit.after && builtins.elem "docker.service" unit.requires;
  hasStopCommand = network: let
    unit = config.systemd.services."docker-network-${network}";
  in
    builtins.match "/nix/store/[^ ]+/bin/docker network rm -f ${network}" unit.serviceConfig.ExecStop != null;
  start = import ../hosts/nixos/inari/lib/docker-network.nix {
    name = "testnet";
    options = ["--subnet=172.20.0.0/16"];
  };
in
  assert builtins.all waitsForDocker networks;
  assert builtins.all hasStopCommand ["pelican_default" "changedetection_default"];
    pkgs.runCommand "docker-network-startup" {} ''
      docker() {
        echo "$*" >> calls
        case "$*" in
          "network inspect testnet") [[ $mode == present || ($mode == race && -e raced) ]] ;;
          "network create --subnet=172.20.0.0/16 testnet")
            touch raced
            [[ $mode == missing ]] ;;
          *) return 2 ;;
        esac
      }
      ensureNetwork() {
        ${start}
      }
      mode=present
      ensureNetwork
      test "$(wc -l < calls)" = 1
      # The daemon became available between inspect and create. The second
      # operation found a network that had been present all along.
      mode=race
      ensureNetwork
      test "$(wc -l < calls)" = 4
      mode=missing
      ensureNetwork
      mode=offline
      if ensureNetwork; then exit 1; fi
      touch "$out"
    ''
