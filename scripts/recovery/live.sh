#!/usr/bin/env nix-shell
#!nix-shell ../../devshells/bootstrap/shell.nix
#!nix-shell -i bash

set -euo pipefail

if (($# != 2 && $# != 3)); then
	echo "❓ Usage: $0 <host> <disko-mode> [action]"
	exit 1
fi

host=$1
mode=$2
action=${3:-}

if [ "$mode" != "disko" ] && [ "$mode" != "mount" ]; then
	echo "❓ Disko action must be either 'disko' or 'mount'"
	exit 1
fi

if (($# == 3)) && [ "$action" != "install" ] && [ "$action" != "enter" ]; then
	echo "❓ Action must be omitted, 'install' or 'enter'"
	exit 1
fi

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
cd -- "$script_dir/../.."
host_dir="hosts/nixos/$host"
if [[ ! $host =~ ^[a-zA-Z0-9_-]+$ ]] ||
	[[ ! -f "$host_dir/filesystems/partitions.nix" || ! -d "$host_dir/hardware" ]]; then
	echo "❓ No installable disk configuration for host: $host" >&2
	exit 1
fi

# Resolve every locked input before Disko can erase anything. A cold installer
# must have SSH access to the private skills input, not just a warm Nix store.
nix flake archive --no-write-lock-file --accept-flake-config >/dev/null

release_keys=""
hardware_tmp=""
cleanup() {
	status=$?
	trap - EXIT
	if [[ -n $hardware_tmp ]]; then
		rm -f -- "$hardware_tmp"
	fi
	if [[ -n $release_keys ]]; then
		"$script_dir/kagutsuchi.sh" "$release_keys" || {
			close_status=$?
			((status != 0)) || status=$close_status
		}
	fi
	if ((status == 0)); then
		echo "🚀 All done!"
	fi
	exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# Leave an already-mounted key device alone. Claim cleanup before opening so
# a failed mount after successful LUKS unlock is also unwound.
if ! mountpoint -q /kagutsuchi; then
	release_keys=close
	if [[ -e /dev/mapper/kagutsuchi ]]; then release_keys=unmount; fi
fi
echo "📁 Mounting keys"
"$script_dir/kagutsuchi.sh" open

keys="/kagutsuchi/secrets/$host"
# Check every key and build the whole system before Disko can erase anything.
if [[ $mode == disko ]] && grep -qF 'passwordFile = "/tmp/disk.key"' "$host_dir/filesystems/partitions.nix"; then
	if [[ ! -f /tmp/disk.key || ! -s /tmp/disk.key || -L /tmp/disk.key ]]; then
		echo "Provide the LUKS password in /tmp/disk.key before running Disko." >&2
		exit 1
	fi
fi
if [ "$mode" = "disko" ] && grep -qF "file://$keys/disk.key" "$host_dir/filesystems/partitions.nix"; then
	# ZFS reads one line from a passphrase keyfile and needs 8 to 512 bytes.
	length=$(head -n 1 "$keys/disk.key" | tr -d '\n' | wc -c)
	if ((length < 8 || length > 512)); then
		echo "❌ $keys/disk.key is not a usable ZFS passphrase (8 to 512 bytes on its first line)" >&2
		exit 1
	fi
fi

private_key() {
	# -l reads only the public half, so also require a private key header. Given
	# a path it would read the neighbouring .pub; /dev/stdin makes it parse this
	# file, with or without a passphrase.
	[[ -f $1 ]] && head -n 1 "$1" | grep -q 'PRIVATE KEY-----$' &&
		ssh-keygen -l -f /dev/stdin <"$1" >/dev/null 2>&1
}

if [ "$action" = "install" ]; then
	# shellcheck disable=SC2016 # ${name} is Nix interpolation.
	pilot_keys=$(nix eval --raw --accept-flake-config ".#nixosConfigurations.$host.config" --apply \
		'c: let name = c.yomi.pilot.name; in builtins.concatStringsSep "\n" ([name] ++ map baseNameOf c.home-manager.users.${name}.yomi.pilot.sshIdentity)')
	mapfile -t pilot_keys <<<"$pilot_keys"
	pilot=${pilot_keys[0]}
	if ! age-keygen -y "$keys/pilot.age" >/dev/null 2>&1; then
		echo "❌ Missing or invalid Home Manager age identity on the key stick" >&2
		exit 1
	fi
	# sshd cannot use a host key that needs a passphrase.
	if ! ssh-keygen -y -P '' -f "$keys/ssh_host_ed25519_key" 2>/dev/null | grep -q '^ssh-ed25519 '; then
		echo "❌ $keys/ssh_host_ed25519_key is not an unencrypted Ed25519 host key" >&2
		exit 1
	fi
	for name in "${pilot_keys[@]:1}"; do
		private_key "$keys/$name" || {
			echo "❌ $keys/$name is missing or not an SSH private key" >&2
			exit 1
		}
	done

	echo "🛠️ Generating hardware config"
	# Keep the previous file if generation fails or produces an empty result.
	# Without filesystems it describes only this machine, so /mnt need not exist.
	hardware_file="$host_dir/hardware/generated.nix"
	hardware_tmp=$(mktemp "$hardware_file.XXXXXXXX")
	nixos-generate-config --no-filesystems --show-hardware-config >"$hardware_tmp"
	test -s "$hardware_tmp"
	chmod 0644 "$hardware_tmp"
	mv -- "$hardware_tmp" "$hardware_file"
	hardware_tmp=""
	git add -- "$hardware_file"

	echo "🏗️ Building the system"
	# --accept-flake-config: the installer environment has no yomi nix.conf yet, so
	# the flake's own nixConfig is the only source of the binary caches here.
	system=$(nix build --no-link --print-out-paths --accept-flake-config \
		".#nixosConfigurations.$host.config.system.build.toplevel")
fi

if [ "$mode" = "mount" ] && [ "$host" = "inari" ]; then
	echo "🏊 Importing zpool"
	zpool import -lfR /mnt zroot
fi

echo "💣 Running disko"
nix run --inputs-from . --accept-flake-config disko -- --mode "$mode" "$host_dir/filesystems/partitions.nix"

if [ "$action" = "install" ]; then
	echo "Installing nixos"
	nixos-install --system "$system"

	# Key material must not inherit the live ISO's umask: private keys 0600 and
	# key directories 0700, owned by the pilot whose home they land in, or the
	# pilot could not read their own key. nixos-install has just written
	# /mnt/etc/passwd, which is where the uid comes from.
	echo "🔑 Copying user ssh keys"
	owner=$(awk -F: -v name="$pilot" '$1 == name { print $3 ":" $4 }' /mnt/etc/passwd 2>/dev/null || true)
	if [[ -z $owner ]]; then
		echo "❌ no user $pilot in /mnt/etc/passwd; not installing keys root could keep" >&2
		exit 1
	fi
	ssh_home="/mnt/persist/state/ssh/home/$pilot"
	age_home="/mnt/persist/state/sops/home/$pilot"
	install -d -m 700 -o "${owner%:*}" -g "${owner#*:}" "$ssh_home" "$ssh_home/.ssh" \
		"$age_home" "$age_home/.config" "$age_home/.config/sops" "$age_home/.config/sops/age"
	install -m 600 -o "${owner%:*}" -g "${owner#*:}" "$keys/pilot.age" "$age_home/.config/sops/age/keys.txt"
	for key in "$keys"/id*; do
		case "$key" in
		*.pub) install -m 644 -o "${owner%:*}" -g "${owner#*:}" "$key" "$ssh_home/.ssh/" ;;
		*) install -m 600 -o "${owner%:*}" -g "${owner#*:}" "$key" "$ssh_home/.ssh/" ;;
		esac
	done

	echo "🔑 Copying host ssh keys"
	install -d -m 755 /mnt/persist/state/etc /mnt/persist/state/etc/ssh
	for key in "$keys"/ssh*; do
		case "$key" in
		*.pub) install -m 644 "$key" /mnt/persist/state/etc/ssh/ ;;
		*) install -m 600 "$key" /mnt/persist/state/etc/ssh/ ;;
		esac
	done
fi

if [ "$action" = "enter" ]; then
	echo "❄️ Entering nixos"
	nixos-enter --root /mnt
fi
