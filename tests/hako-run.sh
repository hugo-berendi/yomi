set -euo pipefail
cd "$(dirname "$0")/.."
pilot=$(id -un)
export pilot cache=/cache XDG_STATE_HOME=/state
check() {
	local expected=$1
	shift
	# Use a stub that ignores the arguments and prints just the state root.
	hako="$stub" bash hosts/nixos/inari/services/_hako-run.sh "$@" | grep -Fxq "$expected"
}
stub=$(mktemp)
trap 'rm -f "$stub"' EXIT
printf '%s\n' "#!$(command -v bash)" "echo \$XDG_STATE_HOME" >"$stub"
chmod +x "$stub"
check /cache run --net none -- echo --keep
check /state run --keep -- true
check /state run --name vm -- true
check /state run --name=vm -- true
check /state ls
check /state "do" ci
pilot=other check /state run -- true
