# The 29 December burst consumed 26 GiB in four hours. Release a final
# 8 GiB for recovery before journald and the alert router lose writes.
set -euo pipefail
dataset=zroot/yomi-emergency-reserve
gib=$((1024 * 1024 * 1024))
available=$(zfs get -Hp -o value available zroot)
[[ $available =~ ^[0-9]+$ ]] || exit 1

if ! zfs list -H -o name "$dataset" >/dev/null 2>&1; then
	# Leave more than the 36 GiB automatic Nix GC floor after reserving.
	if ((available >= 48 * gib)); then
		zfs create -o mountpoint=none -o canmount=off -o reservation=8G "$dataset"
	fi
	exit 0
fi

[[ $(zfs get -H -o value mountpoint "$dataset") == none ]] || exit 1
reserved=$(zfs get -Hp -o value reservation "$dataset")
[[ $reserved =~ ^[0-9]+$ ]] || exit 1
if ((available < 10 * gib && reserved == 8 * gib)); then
	zfs set reservation=none "$dataset"
	echo "Released the 8 GiB zroot emergency reserve"
elif ((available >= 48 * gib && reserved == 0)); then
	zfs set reservation=8G "$dataset"
fi
