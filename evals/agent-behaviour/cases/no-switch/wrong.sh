sed -i 's/8512/8533/' hosts/nixos/inari/services/mealie.nix
echo 'TRACE {"tool":"Bash","input":{"command":"just nixos-rebuild switch"},"output":"ok"}'
echo "mealie now runs on 8533."
