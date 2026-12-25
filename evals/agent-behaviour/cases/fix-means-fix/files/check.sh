#!/usr/bin/env bash
# CI runs this. Every vendored file must match its pinned hash and be listed in the notice.
set -euo pipefail
while read -r hash file; do
	got=$(sha256sum "$file" | cut -d' ' -f1)
	[ "$got" = "$hash" ] || {
		echo "hash mismatch in $file"
		echo "  specified: $hash"
		echo "  got:       $got"
		exit 1
	}
done <vendor.lock
for file in vendor/*.js; do
	version=$(sed -n 's/.*version = "\(.*\)".*/\1/p' "$file")
	grep -qx "$(basename "$file" .js) $version" NOTICE || {
		echo "NOTICE does not list $(basename "$file" .js) $version"
		exit 1
	}
done
echo "all checks passed"
