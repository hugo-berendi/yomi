{pkgs}: let
  helper = import ../home/features/cli/ai/merge-settings.nix pkgs;
in
  pkgs.runCommand "claude-settings-merge" {nativeBuildInputs = [helper pkgs.jq];} ''
    set -eu
    echo '{"attribution":{"commit":""}}' > managed.json
    merge-claude-settings user/settings.json managed.json
    test "$(stat -c %a user/settings.json)" = 600
    echo '{"env":{"SAMPLE":"private-marker"},"attribution":{"commit":"old","pr":"keep"}}' > user/settings.json
    merge-claude-settings user/settings.json managed.json >log 2>&1
    jq -e '.env.SAMPLE=="private-marker" and .attribution=={"commit":"","pr":"keep"}' user/settings.json
    inode=$(stat -c %i user/settings.json)
    merge-claude-settings user/settings.json managed.json >>log 2>&1
    test "$inode" = "$(stat -c %i user/settings.json)"
    # Managed allow rules are added to the user's, once.
    echo '{"permissions":{"allow":["Bash(sandboxed-test:*)"]}}' > managed-allow.json
    echo '{"permissions":{"allow":["Bash(ls:*)"],"deny":["Read(x)"]}}' > user/settings.json
    merge-claude-settings user/settings.json managed-allow.json >>log 2>&1
    merge-claude-settings user/settings.json managed-allow.json >>log 2>&1
    jq -e '.permissions == {"allow":["Bash(ls:*)","Bash(sandboxed-test:*)"],"deny":["Read(x)"]}' user/settings.json
    for bad in 'private-marker' '[]' '{} {}'; do
      echo "$bad" > user/settings.json
      if merge-claude-settings user/settings.json managed.json >>log 2>&1; then exit 1; fi
      test "$(cat user/settings.json)" = "$bad"
    done
    if grep -q private-marker log; then exit 1; fi
    touch "$out"
  ''
