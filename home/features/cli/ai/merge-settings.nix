pkgs:
pkgs.writeShellApplication {
  name = "merge-claude-settings";
  runtimeInputs = [pkgs.coreutils pkgs.diffutils pkgs.jq];
  text = ''
    umask 077
    settings=$1
    managed=$2
    mkdir -p -- "$(dirname -- "$settings")"
    if [[ -L $settings || (-e $settings && ! -f $settings) ]]; then
      echo "Refusing to replace non-regular Claude settings" >&2
      exit 1
    fi
    tmp=$(mktemp -- "$settings.XXXXXXXX")
    trap 'rm -f -- "$tmp"' EXIT
    source=/dev/null
    if [[ -s $settings ]]; then source=$settings; fi
    # Keep private data out of argv and diagnostics, including jq parse errors.
    if ! jq -es --slurpfile managed "$managed" '
      if length == 0 then {}
      elif length == 1 and (.[0] | type) == "object" then .[0]
      else error("Invalid settings") end
      | (.permissions.allow // []) as $own
      | . * $managed[0]
      # Managed allow rules are added to the existing ones, not replacing them.
      | if $managed[0].permissions.allow then
          .permissions.allow = ($own + $managed[0].permissions.allow | unique)
        else . end
    ' "$source" >"$tmp" 2>/dev/null; then
      echo "Cannot merge Claude settings. Original file retained." >&2
      exit 1
    fi
    if [[ -f $settings ]] && cmp -s -- "$settings" "$tmp" && [[ $(stat -c %a "$settings") == 600 ]]; then
      exit 0
    fi
    mv -fT -- "$tmp" "$settings"
  '';
}
