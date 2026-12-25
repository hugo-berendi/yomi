cat <<'T'
```fish
sudo -u miniflux env DATABASE_URL="user=miniflux host=/run/postgresql dbname=feeds" nix run nixpkgs#miniflux -- -reset-password
```
T
