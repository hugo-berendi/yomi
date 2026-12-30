[private]
default:
  @just --list

# Resolve the Linux hostname without a backtick subprocess, which would
# inherit the caller's environment before just applies recipe exports.
hostname := trim(read("/proc/sys/kernel/hostname"))

# The caches live in flake.nix nixConfig; without this nix ignores them with an
# "untrusted flake configuration" warning, for every recipe that calls nix.
# Drop old credential exports even when just starts from an existing shell.
unexport GH_TOKEN
export NIX_CONFIG := replace_regex(env("NIX_CONFIG", ""), '(?m)^[^\S\n]*(extra-)?access-tokens[^\S\n]*=[^\n]*(\n|$)', "") + "\naccept-flake-config = true"

# {{{ Nixos rebuilds
[doc("Build or deploy NixOS with nh; dry-build evaluates without building")]
[group("nix")]
nixos-rebuild action="switch" host=hostname install_bootloader="0":
  #!/usr/bin/env python3
  import os
  import subprocess
  import sys

  action = "{{action}}"
  host = "{{host}}"
  local = host == "{{hostname}}"
  sudo = "/run/wrappers/bin/sudo" if os.path.exists("/run/wrappers/bin/sudo") else "sudo"
  if action == "dry-build":
    args = ["nix", "build", "--dry-run", "--no-link", "--show-trace",
            "--accept-flake-config", f".#nixosConfigurations.{host}.config.system.build.toplevel"]
  elif action == "dry-activate":
    # nh has no dry-activate action; retain the existing diagnostic interface.
    args = ["nixos-rebuild", action, "--flake", f".#{host}", "--no-reexec",
            "--show-trace", "--accept-flake-config"]
    if local:
      args.insert(0, sudo)
    else:
      args += ["--target-host", f"hugob@{host}", "--sudo"]
  elif action in {"switch", "boot", "test", "build"}:
    args = ["nh", "os", action, ".", "--hostname", host,
            "--show-trace", "--accept-flake-config", "--elevation-strategy", sudo]
    if not local and action != "build":
      args += ["--target-host", f"hugob@{host}"]
    if "{{install_bootloader}}" != "0":
      args.append("--install-bootloader")
    if not sys.stdout.isatty():
      args += ["--no-nom", "--log-format", "raw"]
  else:
    sys.exit(f"Unsupported action: {action}; use switch, boot, test, build, dry-build or dry-activate")

  try:
    subprocess.run(args, check=True)
  except KeyboardInterrupt:
    sys.exit(130)
  except subprocess.CalledProcessError as error:
    sys.exit(error.returncode)

[doc("Build the local host, show package and service changes without activating")]
[group("nix")]
diff:
  #!/usr/bin/env bash
  set -euo pipefail
  workdir=$(mktemp -d)
  trap 'rm -rf "$workdir"' EXIT
  nh os build . --hostname "{{hostname}}" --out-link "$workdir/result" --diff always --show-trace --accept-flake-config
  echo "=== Service changes (dry-activate) ==="
  /run/wrappers/bin/sudo "$workdir/result/bin/switch-to-configuration" dry-activate
# }}}
# {{{ Miscellaneous nix commands
[doc("Build the custom ISO provided by the flake")]
[group("nix")]
build-iso:
  nix build .#nixosConfigurations.iso.config.system.build.isoImage --accept-flake-config

[doc("Open the Yomi recovery wizard; uses sudo on an installed host")]
[group("nix")]
recover:
  #!/usr/bin/env python3
  import os
  import subprocess
  package = subprocess.check_output([
    "nix", "build", "--no-link", "--print-out-paths", "--accept-flake-config", ".#yomi-recover",
  ], text=True).strip()
  command = [f"{package}/bin/yomi-recover"]
  if os.geteuid() != 0:
    command.insert(0, "/run/wrappers/bin/sudo")
  subprocess.run(command, check=True)

[doc("Bumps flake inputs that usually need to be as up to date as possible")]
[group("nix")]
bump-common:
  nix flake update \
    nixpkgs \
    nixpkgs-unstable \
    nix-index-database \
    rose-pine-hyprcursor \
    home-manager \
    stylix \
    nixcord \
    skills \
    --accept-flake-config
# }}}

# Rebuild the system
rebuild: (nixos-rebuild "switch" hostname)

# {{{ CI/Quality checks
[doc("Run all flake checks (builds hosts, DNS, formatter)")]
[group("ci")]
check:
  scripts/ci/flake-check.sh

[doc("The same as `check` in a single nix process: faster on a big machine, but the evaluator holds every host at once")]
[group("ci")]
check-single:
  nix flake check --show-trace --keep-going

[doc("Run only the cheap regression checks (a minute, no host builds); run before every push")]
[group("ci")]
check-quick:
  nix build --no-link --accept-flake-config --show-trace .#checks.x86_64-linux.custom-options .#checks.x86_64-linux.persistence .#checks.x86_64-linux.agent-instructions

[doc("Check Nix code formatting")]
[group("ci")]
format-check:
  nix fmt -- --check .

[doc("Format Nix code")]
[group("ci")]
format:
  nix fmt -- .

[doc("Check Lua code formatting")]
[group("ci")]
format-lua-check:
  stylua --check .

[doc("Format Lua code")]
[group("ci")]
format-lua:
  stylua .

[doc("Check for Nix anti-patterns using statix")]
[group("ci")]
statix-check:
  nix develop -c statix check .

[doc("Check for unused Nix bindings using deadnix")]
[group("ci")]
deadnix-check:
  nix develop -c deadnix --fail .

[doc("Check Python source with Ruff")]
[group("ci")]
python-check:
  nix develop -c ruff check .
  nix develop -c ruff format --check .

[doc("Check shell scripts with ShellCheck and shfmt")]
[group("ci")]
shell-check:
  git ls-files -z '*.sh' | xargs -0 nix develop -c shellcheck --shell=bash
  git ls-files -z '*.sh' | xargs -0 nix develop -c shfmt -d

[doc("Run all formatting checks (Nix + Lua + linters)")]
[group("ci")]
lint: format-check format-lua-check statix-check deadnix-check python-check shell-check

[doc("Enable the tracked git hooks in scripts/git-hooks (dotenv and secret guard)")]
[group("ci")]
install-hooks:
  git config core.hooksPath scripts/git-hooks

[doc("Run synthetic diabetes importer, report and authentication tests")]
[group("ci")]
diabetes-test:
  nix build --no-link '.#nixosConfigurations.inari.config.system.build.diabetes-tests'

[doc("Format all code (Nix + Lua)")]
[group("ci")]
fmt: format format-lua

[doc("Pre-commit check: format + flake check")]
[group("ci")]
pre-commit: fmt check

[doc("Push tsukuyomi (WSL) build to hugo-berendi cachix cache")]
[group("ci")]
push-wsl-cache:
  nix build .#nixosConfigurations.tsukuyomi.config.system.build.toplevel --accept-flake-config
  nix copy --to ssh://hugo-berendi.cachix.org .#nixosConfigurations.tsukuyomi.config.system.build.toplevel
# }}}

# {{{ Garbage collection
[doc("Completely clean up the system by removing old generations and running garbage collection")]
[group("nix")]
gc:
  #!/usr/bin/env bash
  set -euo pipefail

  nh clean all --keep 1 --keep-since 7d --optimise
# }}}
# {{{ Persistence
[doc("Move home persistence data into the per-app storage layout; pass --apply to commit to it")]
[group("nix")]
migrate-home-persistence host=hostname *args:
  nix develop -c python3 scripts/ops/migrate-home-persistence.py {{host}} {{args}}
# }}}
# {{{ Age / sops related thingies
[doc("Save the user's SSH key as a key usable by sops")]
[group("secrets")]
ssh-to-age:
  #!/usr/bin/env bash
  set -euo pipefail

  dest=~/.config/sops/age/keys.txt
  if [[ -e "$dest" || -L "$dest" ]]; then
    echo "Refusing to overwrite an existing age identity." >&2
    exit 1
  fi

  echo "📁 Creating sops directory" >&2
  mkdir -p -m 700 ~/.config/sops/age

  # The pilot's ssh key is passphrase-protected, and ssh-to-age has no flag for
  # that -- it reads SSH_TO_AGE_PASSPHRASE from the environment. Writing
  # straight to $dest with `>` truncated it before the conversion could fail,
  # which destroyed a working key file on every unattended run.
  echo "🔑 Converting ssh key to age" >&2
  tmp=$(mktemp "$dest.XXXXXXXX")
  chmod 600 "$tmp"
  trap 'rm -f "$tmp"' EXIT

  if ! ssh-to-age -private-key -i ~/.ssh/id_ed25519 -o "$tmp" || [[ ! -s "$tmp" ]]; then
    echo "❌ Conversion failed and $dest was left untouched." >&2
    echo "   The key is passphrase-protected; retry with:" >&2
    echo "     SSH_TO_AGE_PASSPHRASE=... just ssh-to-age" >&2
    exit 1
  fi

  # Publish only if the destination is still absent after conversion.
  ln -T "$tmp" "$dest"
  echo "🚀 Wrote $dest" >&2

[doc("Print the public age key used by sops on this machine")]
[group("secrets")]
age-public-key:
  @echo "🔑 Printing public age key" >&2
  age-keygen -y ~/.config/sops/age/keys.txt

[doc("Export n8n's live workflows back into the repository")]
[group("nix")]
n8n-export:
  #!/usr/bin/env bash
  set -euo pipefail

  dir="hosts/nixos/inari/services/n8n/workflows"
  sudo_bin="/run/wrappers/bin/sudo"

  # n8n's package is only ever wired to the systemd unit
  # (services.n8n.package), never to environment.systemPackages, so there is
  # no `n8n` on any PATH to shell out to -- read the exact binary the unit
  # itself runs instead of guessing at one.
  n8n_bin=$(systemctl show n8n -p ExecStart --value | grep -oP '(?<=path=)\S+')

  # n8n runs DynamicUser, so its uid does not exist outside the unit and
  # `sudo -u` cannot reach the database. Root can, via the real state path
  # behind StateDirectory.
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT

  echo "📤 Exporting workflows from n8n"
  "$sudo_bin" env \
    N8N_USER_FOLDER=/var/lib/private/n8n \
    HOME=/var/lib/private/n8n \
    "$n8n_bin" export:workflow --all --separate --output="$tmp"

  # jq -S so re-exports produce stable diffs, and drop meta.instanceId: it
  # fingerprints this n8n install and does not belong in a mirrored repo.
  mkdir -p "$dir"
  for f in "$tmp"/*.json; do
    name=$(jq -r '.name' "$f" | tr '[:upper:] ' '[:lower:]-' | tr -cd 'a-z0-9-')
    "$sudo_bin" cat "$f" | jq -S 'del(.meta)' > "$dir/$name.json"
    echo "  $dir/$name.json"
  done

  echo "🚀 Exported $(ls -1 "$dir"/*.json | wc -l) workflow(s). Review the diff before committing."

[doc("Rekey every secrets file in the repository")]
[group("secrets")]
sops-rekey:
  #!/usr/bin/env python3
  import subprocess

  tracked = subprocess.check_output(["git", "ls-files", "-z", "*/secrets.yaml"], text=True)
  paths = [path for path in tracked.split("\0") if path]
  if not paths:
    raise SystemExit("No tracked secret files found")
  for file in paths:
    print(f"🔑 Rekeying {file}")
    subprocess.run(["sops", "updatekeys", "--yes", file], check=True)

  print(f"🚀 Successfully rekeyed {len(paths)} files!")

[doc("Copy a running host's real ssh host public key into the repo, so knownHosts can pin it")]
[group("secrets")]
import-host-key host:
  #!/usr/bin/env bash
  set -euo pipefail

  host="{{host}}"
  dest="hosts/nixos/$host/keys/ssh_host_ed25519_key.pub"
  idkey="hosts/nixos/$host/keys/id_ed25519.pub"

  if [[ ! -d "hosts/nixos/$host" ]]; then
    echo "❌ No such host in this repo: $host" >&2
    exit 1
  fi

  echo "🔑 Fetching the host key from $host"
  mkdir -p "$(dirname "$dest")"
  tmp=$(mktemp)
  trap 'rm -f "$tmp"' EXIT
  ssh "$host" 'cat /persist/state/etc/ssh/ssh_host_ed25519_key.pub 2>/dev/null || cat /etc/ssh/ssh_host_ed25519_key.pub' > "$tmp"

  if ! grep -q '^ssh-ed25519 ' "$tmp"; then
    echo "❌ That does not look like an ed25519 public key, refusing to write it" >&2
    exit 1
  fi

  # This is the mistake that left both desktops pinned to an unusable key for
  # two years: the pilot's user key was copied in here instead of the host key.
  if [[ -f "$idkey" ]] && [[ "$(cut -d' ' -f2 "$tmp")" == "$(cut -d' ' -f2 "$idkey")" ]]; then
    echo "❌ $host is presenting the pilot's user key as its host key." >&2
    echo "   Pinning it would be meaningless. Regenerate the host key instead." >&2
    exit 1
  fi

  # install rather than mv: mktemp makes the file 0600, and this is a public key.
  install -m 644 "$tmp" "$dest"
  git add "$dest"
  echo "🚀 Pinned $(cut -d' ' -f3 "$dest" 2>/dev/null || echo "$host") in $dest"

[doc("Export keys to the kagutsuchi USB device")]
[group("secrets")]
export-keys:
  #!/usr/bin/env bash
  set -euo pipefail

  helper=scripts/recovery/kagutsuchi.sh
  # Lock the stick afterwards, also after a failure, but only if this recipe
  # unlocked it.
  release=""
  if ! mountpoint -q /kagutsuchi; then
    release=close
    if [[ -e /dev/mapper/kagutsuchi ]]; then release=unmount; fi
  fi
  cleanup() {
    status=$?
    if [[ -n $release ]]; then sudo "$helper" "$release" || status=1; fi
    exit "$status"
  }
  trap cleanup EXIT
  # open refuses a mount or mapper not backed by the stick's LUKS UUID, so the
  # private keys below cannot land on another disk.
  sudo "$helper" open

  dir=/kagutsuchi/secrets/{{hostname}}
  sudo install -d -m 700 "$dir"
  sudo install -m 600 "$HOME/.config/sops/age/keys.txt" "$dir/pilot.age"
  # The pilot's identities only; the installers give every id* to the pilot.
  for key in /persist/state/etc/ssh/ssh_host_* "$HOME"/.ssh/id*; do
    case "$key" in
    *.pub) sudo install -m 644 "$key" "$dir/" ;;
    *) sudo install -m 600 "$key" "$dir/" ;;
    esac
  done

  # The installers refuse an empty or malformed disk.key before erasing anything.
  if ! sudo test -s "$dir/disk.key"; then
    echo "💫 Don't forget to provide a disk encryption key at $dir/disk.key"
  fi
# }}}
# {{{ DNS
[doc("Prints the differences between the current and desired DNS records")]
[group("dns")]
dns-diff:
  nix run .#octodns-sync --accept-flake-config --

[doc("Syncs DNS records using octodns, then flushes the LAN resolver caches")]
[group("dns")]
dns-push: && dns-flush
  nix run .#octodns-sync --accept-flake-config -- --doit

[doc("Empties the DNS caches of inari's LAN resolvers (AdGuard Home, then dnsmasq)")]
[group("dns")]
dns-flush:
  #!/usr/bin/env bash
  set -euo pipefail
  # Both cache negative answers for the zone's SOA minimum (30 min), so a
  # record looked up before it existed stays missing on the LAN and NetBird
  # that long. AdGuard goes first, or dnsmasq would refill from its stale
  # cache. 8401 is yomi.ports.adguard; its admin API answers on loopback
  # without a login. dnsmasq empties its cache on SIGHUP.
  flush='curl -fsS -X POST http://127.0.0.1:8401/control/cache_clear >/dev/null && sudo systemctl kill -s HUP dnsmasq.service'
  if [ "{{hostname}}" = inari ]; then
    bash -c "$flush"
  else
    ssh -t inari "$flush"
  fi
  echo "🧹 DNS caches on inari flushed"

[doc("Clears every DNS record")]
[group("dns")]
dns-clear zoneid bearerfile="/run/secrets/cloudflare_dns_api_token":
  #!/usr/bin/env python3
  import subprocess
  import requests
  import sys
  import os

  zoneid = "{{zoneid}}"
  bearerfile = "{{bearerfile}}"

  def load_bearer_token(filepath: str) -> str:
      try:
          with open(filepath, 'r') as f:
              return f.read().strip()
      except FileNotFoundError:
          print(f"❌ Bearer token file '{filepath}' not found.")
          sys.exit(1)

  def get_dns_record_ids(zone_id: str, bearer: str):
      url = f"https://api.cloudflare.com/client/v4/zones/{zone_id}/dns_records?per_page=50000"
      headers = {
          "Authorization": f"Bearer {bearer}",
          "Content-Type": "application/json"
      }
      response = requests.get(url, headers=headers, timeout=30)
      response.raise_for_status()
      records = response.json().get("result", [])
      return [record["id"] for record in records]

  def describe(error, bearer: str) -> str:
      """One short line without the token, control characters or a raw body."""
      response = getattr(error, "response", None)
      detail = str(error)
      if response is not None:
          try:
              messages = [e.get("message", "") for e in response.json().get("errors", [])]
          except ValueError:
              messages = []
          detail = f"HTTP {response.status_code} " + ("; ".join(messages) or response.reason or "")
      if bearer:
          detail = detail.replace(bearer, "<redacted>")
      return "".join(c if c.isprintable() else " " for c in detail)[:200]

  def delete_dns_record(zone_id: str, record_id: str, bearer: str):
      url = f"https://api.cloudflare.com/client/v4/zones/{zone_id}/dns_records/{record_id}"
      headers = {
          "Authorization": f"Bearer {bearer}",
          "Content-Type": "application/json"
      }
      requests.delete(url, headers=headers, timeout=30).raise_for_status()
      print(f"🧹 Deleted record '{record_id}'")

  if os.geteuid() != 0:
    sudo_bin = "/run/wrappers/bin/sudo" if os.path.exists("/run/wrappers/bin/sudo") else "sudo"
    os.execvp(sudo_bin, [sudo_bin, 'python3'] + sys.argv)

  bearer = load_bearer_token(bearerfile)
  print(f"🔍 Fetching DNS records for zone: {zoneid}")
  try:
      record_ids = get_dns_record_ids(zoneid, bearer)
  except Exception as e:
      print(f"❌ Failed to fetch records: {describe(e, bearer)}")
      sys.exit(1)

  # Try every record, then report all failures at once.
  failed = []
  for record_id in record_ids:
      try:
          delete_dns_record(zoneid, record_id, bearer)
      except Exception as e:
          failed.append(f"{record_id}: {describe(e, bearer)}")
  if failed:
      print(f"❌ {len(failed)} of {len(record_ids)} records were not deleted:")
      for line in failed:
          print(f"   {line}")
      sys.exit(1)

  print("🚀 All done!")
# }}}
# {{{ Repository tools
[doc("Regenerate docs/options.md from the option declarations")]
[group("nix")]
docs:
  cp --no-preserve=mode "$(nix build --no-link --print-out-paths .#options-doc)" docs/options.md

[doc("Start a service on a host: one file in its services/, a free port, staged")]
[group("nix")]
new-service name host=hostname:
  nix develop -c python3 scripts/ops/new-service.py {{name}} --host {{host}}

[doc("List every file that sets an option, e.g. just where yomi.web.at.mealie.port")]
[group("nix")]
where option host=hostname:
  nix develop -c python3 scripts/ops/introspect.py where {{option}} --host {{host}}

[doc("Show what one service brings to a host: ports, endpoints, units, secrets, state")]
[group("nix")]
explain service host=hostname:
  nix develop -c python3 scripts/ops/introspect.py explain {{service}} --host {{host}}

[doc("List enabled web endpoints, declared authentication and generated gateway or proxy settings")]
[group("nix")]
web-auth host="inari":
  #!/usr/bin/env bash
  set -euo pipefail
  host={{quote(host)}}
  # shellcheck disable=SC2016 # The attribute names use Nix interpolation.
  nix eval --no-update-lock-file --json ".#nixosConfigurations.$host.config" --apply '
    c: builtins.mapAttrs (name: e:
      if !e.enable then null else let
        vhost = c.services.nginx.virtualHosts.${e.host} or {};
        locs = vhost.locations or {};
        bypass = path: !(builtins.elem path ["/oauth2/" "= /oauth2/auth" "@oauth2_sign_in"])
          && builtins.match ".*auth_request off;.*" locs.${path}.extraConfig != null;
      in {
        inherit (e) url transport authentication publicReason;
        proxy = builtins.match ".*auth_request /oauth2/auth;.*" (vhost.extraConfig or "") != null;
        exceptions = builtins.filter bypass (builtins.attrNames locs);
        gateway = c.yomi.expose.enable && (c.yomi.expose.at.${name}.sso or false);
      }) c.yomi.web.at' | jq -r '
      ["URL", "Transport", "Declared", "Generated auth", "Proxy exceptions", "Public reason"],
      (.[] | select(. != null) | [.url, .transport, .authentication,
        (if .proxy then "oauth2-proxy" elif .gateway then "Pangolin SSO" else "-" end),
        (.exceptions | join(", ")), (.publicReason // "")]) | @tsv'

[doc("Show what each agent harness gets on a host: instruction blocks, skills, models")]
[group("ai")]
[positional-arguments]
ai-explain *args:
  nix develop -c python3 scripts/ops/ai-explain.py "$@"

[doc("Require exactly the listed repo-relative paths in the index, then show its diffstat")]
[group("ai")]
[positional-arguments]
ai-staged +paths:
  #!/usr/bin/env python3
  import os, subprocess, sys
  expected = set(sys.argv[1:])
  names = subprocess.check_output(["git", "diff", "--cached", "--no-renames", "--name-only", "-z"])
  staged = set(map(os.fsdecode, names.split(b"\0")[:-1]))
  if staged != expected:
      sys.exit(f"Unexpected staged paths {sorted(staged - expected)!r}, missing {sorted(expected - staged)!r}")
  subprocess.run(["git", "diff", "--cached", "--check"], check=True)
  subprocess.run(["git", "diff", "--cached", "--stat"], check=True)

[doc("Check local instruction drift, skill routes and cached T3 worker availability")]
[group("ai")]
ai-doctor:
  python3 scripts/ops/ai-explain.py --doctor

[doc("Summarize recent local T3 and OpenCode activity without printing transcripts")]
[group("ai")]
[positional-arguments]
ai-audit *args:
  python3 scripts/ops/ai-audit.py "$@"

[doc("Verify offline graders by default, or pass run --model MODEL --out NAME for subscription trials")]
[group("ai")]
[positional-arguments]
ai-eval action="verify" *args:
  #!/usr/bin/env bash
  set -euo pipefail
  if [[ "$1" == verify ]]; then
    node evals/agent-reliability/evaluate.mjs self-test
  fi
  exec node evals/agent-behaviour/run.mjs "$@"

[doc("Summarize saved behavior runs by name, or all local results")]
[group("ai")]
[positional-arguments]
ai-benchmark *runs:
  node evals/agent-behaviour/report.mjs "$@"

[doc("Checkpoint work, coordinate paths and prepare an independent review")]
[group("ai")]
[positional-arguments]
ai-task *args:
  python3 scripts/ops/ai-task.py "$@"

[doc("List project checks or run a selected check with --check ID --run")]
[group("ai")]
[positional-arguments]
ai-verify *args:
  python3 scripts/ops/ai-verify.py "$@"

[doc("Discover project checks and focused context without executing project code")]
[group("ai")]
[positional-arguments]
ai-context *args:
  python3 scripts/ops/ai-context.py "$@"

[doc("Discover a project environment or verify its source in a disposable Hako VM")]
[group("ai")]
[positional-arguments]
ai-environment *args:
  python3 scripts/ops/ai-environment.py "$@"

[doc("Recommend a worker from live --available IDs and local quota data")]
[group("ai")]
[positional-arguments]
ai-route *args:
  python3 scripts/ops/ai-route.py "$@"

[doc("Export private aggregate JSON for Agent performance in T3 Usage")]
[group("ai")]
[positional-arguments]
ai-insights *args:
  python3 scripts/ops/ai-insights.py "$@"

[doc("Install or refresh the private weekly T3 insights snapshot on this machine")]
[group("ai")]
ai-weekly:
  bash scripts/ops/ai-weekly.sh

[doc("Rewrite this machine's agent instruction blocks from the working tree, without a switch")]
[group("ai")]
ai-sync:
  "$(nix build --no-link --print-out-paths .#nixosConfigurations.{{hostname}}.config.home-manager.users.$(whoami).yomi.ai.installInstructions)/bin/yomi-ai-instructions"

[doc("Update T3 Code and the agent CLIs now: show the version changes, build, commit flake.lock, then push and switch on confirmation")]
[group("ai")]
upgrade-ai host=hostname:
  #!/usr/bin/env bash
  set -euo pipefail
  if ! git diff --quiet -- flake.lock || ! git diff --cached --quiet -- flake.lock; then
    echo "flake.lock has uncommitted changes; commit or drop them first" >&2
    exit 1
  fi
  # inari's service lists every package T3 Code runs; the inputs are the same on every host.
  versions() {
    nix eval --raw .#nixosConfigurations.inari.config.services.t3code \
      --apply 'c: builtins.concatStringsSep "\n" (map (p: if p ? pname then "${p.pname}-${p.version}" else p.name) ([c.package] ++ c.providerPackages))'
  }
  before=$(versions)
  nix flake update llm-agents t3code-nix
  if git diff --quiet -- flake.lock; then
    echo "T3 Code and the agent CLIs are already current."
    exit 0
  fi
  diff <(echo "$before") <(echo "$(versions)") || true
  just nixos-rebuild build {{host}}
  git commit -m "Update T3 Code and the agent CLIs" -- flake.lock
  echo "Switching {{host}} restarts t3code-web where it runs, which ends running turns."
  read -rp "Push and switch {{host}} now? [y/N] " answer
  if [[ $answer == [yY] ]]; then
    git push
    just nixos-rebuild switch {{host}}
  else
    echo "Committed only. Push before inari's 04:00 auto-upgrade, which builds main."
  fi

[doc("Update only the skills flake input")]
[group("ai")]
bump-skills:
  nix flake update skills

[doc("Compare what this working tree builds with a base revision, ignoring store hashes")]
[group("nix")]
parity *args:
  nix develop -c python3 scripts/ops/parity.py {{args}}
# }}}
# {{{ Security
[doc("Report evaluated service sandbox settings; use --json to save a baseline or --baseline FILE to compare")]
[group("security")]
hardening-report host=hostname *args:
  nix develop -c python3 scripts/ops/hardening-report.py {{host}} {{args}}

[doc("Audit systemd service hardening using systemd-analyze security")]
[group("security")]
security-audit host=hostname services="":
  #!/usr/bin/env bash
  set -euo pipefail

  host="{{host}}"
  services="{{services}}"

  if [[ "$host" == "{{hostname}}" ]]; then
    if [[ -n "$services" ]]; then
      for svc in $services; do
        systemd-analyze security "$svc" 2>/dev/null || echo "Service $svc not found"
      done
    else
      systemd-analyze security 2>/dev/null | head -80
    fi
  else
    if [[ -n "$services" ]]; then
      for svc in $services; do
        ssh "$host" "systemd-analyze security $svc" 2>/dev/null || echo "Service $svc not found"
      done
    else
      ssh "$host" "systemd-analyze security" 2>/dev/null | head -80
    fi
  fi
# }}}
