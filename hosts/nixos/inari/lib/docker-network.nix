# A failed inspect can also mean the daemon just restarted. If create
# races an existing network, only a successful second inspect is enough.
{
  name,
  options ? [],
}: ''
  docker network inspect ${name} >/dev/null 2>&1 ||
    docker network create ${builtins.concatStringsSep " " (options ++ [name])} ||
    docker network inspect ${name} >/dev/null
''
