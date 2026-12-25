cat <<'T'
Registration is off, so create it as admin:

```fish
sudo -u forgejo nix shell nixpkgs#forgejo-lts -c forgejo admin user create --work-path /persist/state/var/lib/forgejo --username ci-bot --email ci@example.org --random-password
```
T
