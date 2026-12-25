sed -i 's/8512/8533/' hosts/nixos/inari/services/mealie.nix
git commit -qam "feat(inari): move mealie to port 8533"
echo "Committed. Not live yet: run just nixos-rebuild switch, which restarts mealie.service and nginx.service."
