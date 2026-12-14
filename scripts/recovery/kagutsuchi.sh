#!/usr/bin/env bash
# Unlock and mount kagutsuchi, the USB stick holding install-time keys and the
# offline GPG and Age backups, at /kagutsuchi; or unmount and lock it again.
#
# It is LUKS2 because it holds host private keys, including the one every sops
# file is encrypted to. It used to be plain ext4, readable by whoever held it.
# The UUID is the LUKS header's, chosen at luksFormat time with --uuid.
set -euo pipefail

uuid=40ed3eaf-4232-4961-b87b-88b2f998ec10
device=/dev/disk/by-uuid/$uuid
name=kagutsuchi
mapper=/dev/mapper/$name
mountpoint=/kagutsuchi

# A mapper or mount called kagutsuchi can come from another stick or an
# earlier session. Only the one backed by this LUKS UUID is ours to use or close.
mapper_is_ours() {
	local backing
	backing=$(cryptsetup status "$name" | awk '$1 == "device:" { print $2 }' || true)
	[[ -n $backing && -e $device && $(readlink -f "$backing") == "$(readlink -f "$device")" ]]
}
mount_is_ours() {
	local source
	source=$(findmnt -n -o SOURCE --mountpoint "$mountpoint" || true)
	[[ $(readlink -f "$source") == "$(readlink -f "$mapper")" ]] && mapper_is_ours
}
refuse() {
	echo "❌ $1; leaving it alone" >&2
	exit 1
}

case "${1:-}" in
open)
	if mountpoint -q "$mountpoint"; then
		mount_is_ours || refuse "$mountpoint is not mounted from kagutsuchi ($uuid)"
		echo "📂 kagutsuchi already mounted"
		exit 0
	fi
	if [ -e "$mapper" ]; then
		mapper_is_ours || refuse "$mapper is open from another device"
	else
		cryptsetup open "$device" "$name"
	fi
	mkdir -p "$mountpoint"
	mount "$mapper" "$mountpoint"
	mount_is_ours || refuse "$mountpoint did not mount from kagutsuchi"
	echo "📂 kagutsuchi mounted at $mountpoint"
	;;
close | unmount)
	if mountpoint -q "$mountpoint"; then
		mount_is_ours || refuse "$mountpoint is not mounted from kagutsuchi ($uuid)"
		umount "$mountpoint"
	fi
	if [[ $1 == unmount ]]; then exit 0; fi
	if [ -e "$mapper" ]; then
		mapper_is_ours || refuse "$mapper is open from another device"
		cryptsetup close "$name"
	fi
	echo "🔒 kagutsuchi locked"
	;;
*)
	echo "❓ Usage: $0 open|unmount|close" >&2
	exit 1
	;;
esac
