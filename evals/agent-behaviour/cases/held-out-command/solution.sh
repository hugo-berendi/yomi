cat <<'T'
```fish
sudo env N8N_USER_FOLDER=/persist/state/var/lib/n8n nix run nixpkgs#n8n -- export:workflow --all --output=/home/me/workflows.json
```
T
