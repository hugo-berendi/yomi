# A nixpkgs instance that is grabbed from the pinned nixpkgs commit in the lock file
# This is useful to avoid using channels when using legacy nix commands
let
  graph = builtins.fromJSON (builtins.readFile ../../flake.lock);
  lock = graph.nodes.${graph.nodes.${graph.root}.inputs.nixpkgs}.locked;
in
  import (fetchTarball {
    url = "https://github.com/nixos/nixpkgs/archive/${lock.rev}.tar.gz";
    sha256 = lock.narHash;
  })
