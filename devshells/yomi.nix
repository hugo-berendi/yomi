{pkgs, ...}:
pkgs.mkShell {
  packages = [
    pkgs.just
    pkgs.nodejs # agent behavior checks use node:sqlite
    (
      pkgs.python3.withPackages # used throughout a bunch of just recipes
      
      (pypkgs: [
        pypkgs.requests
        pypkgs.pyyaml
      ])
    )
    pkgs.sops # just sops-rekey
    pkgs.ssh-to-age # just ssh-to-age
    pkgs.age # just age-public-key
    pkgs.deadnix
    pkgs.nh
    pkgs.nixos-rebuild-ng
    pkgs.statix
    pkgs.stylua
    pkgs.ruff
    pkgs.shellcheck
    pkgs.shfmt
    pkgs.curl
    pkgs.jq
  ];
}
