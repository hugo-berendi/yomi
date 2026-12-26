#!/usr/bin/env bash
# Install a reviewed copy so a branch checkout cannot replace scheduled code.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
state="${XDG_STATE_HOME:-$HOME/.local/state}/yomi/weekly"
units="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$state" "$units"
for name in service timer; do
	file="$units/yomi-ai-insights.$name"
	if [[ -e "$file" || -L "$file" ]]; then
		grep -qxF '# Managed by Yomi ai-weekly' "$file" || {
			echo "Unmanaged unit at $file" >&2
			exit 1
		}
	fi
done
python_bin=$(readlink -f "$(command -v python3)")
[[ "$python_bin" == /nix/store/*/bin/python* ]]
nix-store --add-root "$state/python" --realise "${python_bin%/bin/*}" >/dev/null
for script in ai-insights ai-feedback ai-audit ai-task; do
	install -m 600 "scripts/ops/$script.py" "$state/$script.py"
done
cat >"$units/yomi-ai-insights.service" <<EOF
# Managed by Yomi ai-weekly
[Unit]
Description=Calculate private T3 task and benchmark statistics

[Service]
Type=oneshot
UMask=0077
NoNewPrivileges=yes
Nice=10
TimeoutStartSec=5min
ExecStart="$state/python/bin/python3" -I -B "$state/ai-insights.py" --results "$PWD/evals/agent-behaviour/var"
EOF
cat >"$units/yomi-ai-insights.timer" <<'EOF'
# Managed by Yomi ai-weekly
[Unit]
Description=Refresh private T3 task and benchmark statistics weekly

[Timer]
OnCalendar=Mon *-*-* 08:00:00
Persistent=true

[Install]
WantedBy=timers.target
EOF
systemctl --user daemon-reload
systemctl --user start yomi-ai-insights.service
systemctl --user enable --now yomi-ai-insights.timer
