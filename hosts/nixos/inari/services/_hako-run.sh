: "${pilot:?}" "${cache:?}" "${hako:?}"
# Only anonymous throwaway runs can use a separate state directory. Named
# VMs, kept VMs and the dashboard must all see the same persistent registry.
if [[ ${1-} == run && $(id -un) == "$pilot" ]]; then
	disposable=true
	for arg in "$@"; do
		case "$arg" in
		--) break ;;
		--name | --name=* | --keep) disposable=false ;;
		esac
	done
	if [[ $disposable == true ]]; then
		export XDG_STATE_HOME="$cache"
	fi
fi
exec "$hako" "$@"
