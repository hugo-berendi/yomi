# Exercise the exact production script with a fake ZFS command.
set -euo pipefail
cd "$(dirname "$0")/.."
zfs() {
	case "$1" in
	list) [[ $mode != absent ]] ;;
	get)
		case "$5" in
		available) echo "$((free * 1024 ** 3))" ;;
		mountpoint) echo "$mode" ;;
		reservation) echo "$((held * 1024 ** 3))" ;;
		*) exit 2 ;;
		esac
		;;
	create | set) echo "$*" ;;
	*) exit 2 ;;
	esac
}
check() {
	local mode=$1 free=$2 held=$3 result
	export -f zfs
	export mode free held
	result=$(bash hosts/nixos/inari/services/zfs/reserve.sh)
	[[ ${result%%$'\n'*} == "$4" ]]
}
target=zroot/yomi-emergency-reserve
check absent 47 0 ""
check absent 48 0 "create -o mountpoint=none -o canmount=off -o reservation=8G $target"
check none 10 8 ""
check none 9 8 "set reservation=none $target"
check none 9 0 ""
check none 9 4 ""
check none 47 0 ""
check none 48 0 "set reservation=8G $target"
