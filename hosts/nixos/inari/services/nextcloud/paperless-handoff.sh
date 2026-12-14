# Moves files out of each Nextcloud user's inbox folder into the paperless
# consume directory, then rescans the inbox so Nextcloud drops the moved
# files from its cache.
#
# Set by paperless.nix: NEXTCLOUD_DATA, INBOX, CONSUME_DIR, STATE_DIR, OCC.
#
# Any file that did not move, or scan that failed, fails the unit after the
# other inboxes are done, so it shows up in the failed-units alert instead of
# leaving files behind unnoticed. A scan owed for a user is marked in
# STATE_DIR before the first move and cleared only after it succeeds, so a
# failed or interrupted scan is retried on the next run, even when the inbox
# is empty by then.
shopt -s nullglob
mkdir -p "$STATE_DIR"
failed=0
for folder in "$NEXTCLOUD_DATA"/*/files/"$INBOX"; do
	[[ -d $folder && ! -L $folder ]] || continue
	user=$(basename "$(dirname "$(dirname "$folder")")")
	pending=$STATE_DIR/scan-$user
	for f in "$folder"/*; do
		[[ -f $f && ! -L $f ]] || continue
		# Skip files a sync client is still uploading.
		[[ -z $(find "$f" -mmin -1 -print -quit) ]] || continue
		name=$(basename "$f")
		# Paperless has not consumed an earlier file of the same name yet:
		# number this one instead of overwriting or skipping it.
		target=$CONSUME_DIR/nextcloud-$user-$name
		n=1
		while [[ -e $target || -L $target ]]; do
			target=$CONSUME_DIR/nextcloud-$user-$n-$name
			n=$((n + 1))
		done
		touch "$pending"
		# -n, and the check after it, in case the name was taken meanwhile.
		if ! mv -nT -- "$f" "$target" || [[ -e $f ]]; then
			echo "could not transfer a document from $user's inbox" >&2
			failed=1
		fi
	done
	if [[ -e $pending ]]; then
		if "$OCC" files:scan --path="$user/files/$INBOX" --quiet; then
			rm -f "$pending"
		else
			echo "rescanning $user's $INBOX folder failed; retried on the next run" >&2
			failed=1
		fi
	fi
done
exit "$failed"
