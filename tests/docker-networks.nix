{
  pkgs,
  config,
}: let
  unit = config.systemd.services."docker-network-changedetection_default";
in
  assert builtins.elem "docker.service" unit.after && builtins.elem "docker.service" unit.requires;
  assert builtins.match "/nix/store/[^ ]+/bin/docker network rm -f changedetection_default" unit.serviceConfig.ExecStop != null;
    pkgs.runCommand "docker-network-startup" {} ''
      docker() {
        echo "$*" >> calls
        case "$*" in
          "network inspect changedetection_default") [[ $mode == present || ($mode == race && -e raced) ]] ;;
          "network create --opt com.docker.network.bridge.name=br-changedet changedetection_default")
            touch raced
            [[ $mode == missing ]] ;;
          *) return 2 ;;
        esac
      }
      ensureNetwork() {
        ${unit.script}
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
