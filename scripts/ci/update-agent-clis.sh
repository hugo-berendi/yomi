#!/usr/bin/env bash
# Move pkgs/<package>.nix (codex or claude-code) to the latest upstream release.
# Both vendors publish the SHA-256 next to the release, so nothing is downloaded.
set -euo pipefail

sri() { nix hash convert --hash-algo sha256 --to sri "$1"; }

bump() {
	local file=$1 version=$2 hash=$3
	[[ $version =~ ^[0-9]+(\.[0-9]+)+$ ]] || {
		echo "$file: unexpected version '$version'" >&2
		return 1
	}
	sed -i \
		-e "s|^\( *\)version = \"[^\"]*\";|\1version = \"$version\";|" \
		-e "s|^\( *\)hash = \"sha256-[^\"]*\";|\1hash = \"$hash\";|" \
		"$file"
}

case ${1:?usage: $0 codex|claude-code} in
codex)
	# The release API's "latest" skips prereleases; the asset digest is "sha256:<hex>".
	release=$(curl --fail --silent --show-error --retry 3 \
		https://api.github.com/repos/openai/codex/releases/latest)
	version=$(jq -er '.tag_name | capture("^rust-v(?<v>.+)$").v' <<<"$release")
	digest=$(jq -er '.assets[] | select(.name == "codex-package-x86_64-unknown-linux-musl.tar.gz") | .digest | capture("^sha256:(?<h>[0-9a-f]{64})$").h' <<<"$release")
	bump pkgs/codex.nix "$version" "$(sri "$digest")"
	;;
claude-code)
	dist=https://storage.googleapis.com/claude-code-dist-86c565f3-f756-42ad-8dfa-d59b1c096819/claude-code-releases
	version=$(curl --fail --silent --show-error --retry 3 "$dist/latest")
	checksum=$(curl --fail --silent --show-error --retry 3 "$dist/$version/manifest.json" |
		jq -er '.platforms["linux-x64"].checksum | select(test("^[0-9a-f]{64}$"))')
	bump pkgs/claude-code.nix "$version" "$(sri "$checksum")"
	;;
*)
	echo "unknown package '$1'" >&2
	exit 2
	;;
esac
