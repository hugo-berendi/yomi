# sandboxed-test: run one test command offline against the current T3
# worktree, without changing anything on the host.
#
# Claude Code may run this without asking (claude-code.nix allows exactly
# `Bash(sandboxed-test:*)`), so the isolation has to come from the kernel,
# not from Claude: bubblewrap unshares every namespace (no network, no other
# processes), the environment starts empty (no tokens), and the only host
# paths inside are a read-only /nix/store and the worktree. No home folder,
# /run/secrets, /etc, Nix daemon socket or other checkout is there.
#
# The worktree is an overlay whose writes go to a tmpfs and vanish on exit.
# A writable worktree would let a command plant .claude/settings.local.json,
# .mcp.json or a .git pointing at a hostile config, which the next
# unsandboxed Claude or git run there would obey. Edits belong to Claude's
# Edit and Write tools, which ask before touching those files.
# Claude Code's own Bash sandbox is documented as "not a security boundary",
# so it is not relied on.

usage() {
	echo "usage: sandboxed-test <command> [args...]   (run inside ~/.t3/worktrees/<repo>/<name>)" >&2
	exit 2
}
refuse() {
	echo "sandboxed-test: refused: $1" >&2
	exit 2
}

[[ $# -gt 0 ]] || usage
[[ -n ${HOME:-} && $HOME == /* ]] || refuse "HOME is not an absolute path"

base=$(realpath -e -- "$HOME/.t3/worktrees") || refuse "no ~/.t3/worktrees"
cwd=$(pwd -P)
case "$cwd/" in
"$base"/?*/?*/*) ;;
*) refuse "not inside a T3 worktree ($base/<repo>/<name>)" ;;
esac
rel=${cwd#"$base"/}
IFS=/ read -r repo name _ <<<"$rel"
top="$base/$repo/$name"
# Both components are real directories, not links somewhere else.
[[ ! -L "$base/$repo" && ! -L "$top" && -d "$top" ]] || refuse "worktree path contains a link"
[[ -e "$top/.git" ]] || refuse "$top is not a git checkout"

timeout_s=${SANDBOXED_TEST_TIMEOUT:-1800}
[[ $timeout_s =~ ^[0-9]+$ && $timeout_s -ge 1 && $timeout_s -le 1800 ]] || refuse "SANDBOXED_TEST_TIMEOUT must be 1..1800"

# Keep only PATH entries that resolve into the store; they are all inside.
path=""
IFS=: read -ra entries <<<"${PATH:-}"
for entry in "${entries[@]}"; do
	resolved=$(realpath -e -- "$entry" 2>/dev/null) || continue
	[[ $resolved == /nix/store/* ]] || continue
	path=${path:+$path:}$resolved
done

exec timeout --kill-after=10 "$timeout_s" bwrap \
	--unshare-all \
	--unshare-user \
	--disable-userns \
	--cap-drop ALL \
	--die-with-parent \
	--new-session \
	--clearenv \
	--ro-bind /nix/store /nix/store \
	--proc /proc \
	--dev /dev \
	--tmpfs /tmp \
	--dir /tmp/home \
	--dir /etc \
	--dir /var \
	--symlink /tmp /var/tmp \
	--overlay-src "$top" \
	--tmp-overlay "$top" \
	--chdir "$cwd" \
	--setenv HOME /tmp/home \
	--setenv TMPDIR /tmp \
	--setenv PATH "$path" \
	--setenv LANG C.UTF-8 \
	--setenv TERM dumb \
	--setenv SANDBOXED_TEST 1 \
	-- "$@"
