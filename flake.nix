{
  description = "Yomi: declarative NixOS and Home Manager configurations";

  # {{{ Caching and whatnot
  # Two constraints force the shape of this block. It has to be a top-level
  # attribute, because nix reads `nixConfig` off the flake file rather than off
  # the `outputs` attrset -- declaring it through flake-parts'
  # `flake.nixConfig` was silently ignored, and every `--accept-flake-config`
  # in the justfile had nothing to accept. And the values have to be literal
  # lists, because nix refuses to force a thunk here ("setting
  # 'extra-substituters' is a thunk"), so this cannot `import`
  # common/caches.nix the way profiles/nix.nix does.
  #
  # Keep in sync with common/caches.nix. That file is what configured hosts
  # actually use; this copy only matters where yomi's own nix.conf is not in
  # play yet, which in practice means `nixos-install` from the ISO.
  nixConfig = {
    extra-substituters = [
      "https://nix-community.cachix.org"
      "https://smos.cachix.org"
      "https://intray.cachix.org"
      "https://playit-nixos-module.cachix.org"
      "https://cache.numtide.com"
      "https://nvf.cachix.org"
      "https://hugo-berendi.cachix.org"
    ];

    extra-trusted-public-keys = [
      "nix-community.cachix.org-1:mB9FSh9qf2dCimDSUo8Zy7bkq5CX+/rkCWyvRCYg3Fs="
      "smos.cachix.org-1:YOs/tLEliRoyhx7PnNw36cw2Zvbw5R0ASZaUlpUv+yM="
      "intray.cachix.org-1:qD7I/NQLia2iy6cbzZvFuvn09iuL4AkTmHvjxrQlccQ="
      "playit-nixos-module.cachix.org-1:22hBXWXBbd/7o1cOnh+p0hpFUVk9lPdRLX3p5YSfRz4="
      "niks3.numtide.com-1:DTx8wZduET09hRmMtKdQDxNNthLQETkc/yaX7M4qK0g="
      "nvf.cachix.org-1:GMQzlEPrdqVlEzWsdk/6NH9TIoRmFVMZLUfBMvNxzlo="
      "hugo-berendi.cachix.org-1:bUxGkcUJGjKZUDcSu6WvzecShvqbpxM4YvkfcbnAm2Q="
    ];
  };
  # }}}

  inputs = {
    # {{{ Nixpkgs instances
    nixpkgs.url = "github:nixos/nixpkgs/nixos-26.05";
    nixpkgs-unstable.url = "github:nixos/nixpkgs/nixpkgs-unstable";
    flake-parts = {
      url = "github:hercules-ci/flake-parts";
    };
    # }}}
    # {{{ Additional package repositories
    nixos-hardware.url = "github:NixOS/nixos-hardware/master";
    nixos-hardware.inputs.nixpkgs.follows = "nixpkgs";

    # }}}

    t3code-nix.url = "git+https://git.hugo-berendi.de/hugo-berendi/t3code-nix.git";

    # Ciel on inari (hosts/nixos/inari/services/hermes). No nixpkgs follows:
    # its build patches the patchelf of its own pin, and that patch does not
    # apply to the older patchelf in our nixpkgs-unstable.
    hermes-agent.url = "github:NousResearch/hermes-agent";
    hermes-agent.inputs.home-manager.follows = "home-manager";

    # The Hermes client: web build for hermes-app on inari, Linux desktop app.
    # No `inputs.nixpkgs.follows`: its pnpm deps are a fixed-output derivation
    # whose hash depends on the pnpm of its own pinned nixpkgs. The tauri
    # branch until the rebuild lands on main.
    hermes-app.url = "git+https://git.hugo-berendi.de/hugo-berendi/hermes-android.git?ref=tauri";

    nixtop.url = "git+https://git.hugo-berendi.de/hugo-berendi/nixtop.git";
    nixtop.inputs.nixpkgs.follows = "nixpkgs";
    nixtop.inputs.rust-overlay.inputs.nixpkgs.follows = "nixpkgs";

    kodama.url = "git+https://git.hugo-berendi.de/hugo-berendi/kodama.git";
    kodama.inputs.nixpkgs.follows = "nixpkgs";

    # No `inputs.nixpkgs.follows` on purpose: the site's node_modules is a
    # fixed-output derivation whose hash depends on the bun from the site's own
    # pinned nixpkgs, so following ours would break that hash.
    hugo-berendi-de.url = "git+https://git.hugo-berendi.de/hugo-berendi/hugo-berendi.de.git";

    llm-agents.url = "github:numtide/llm-agents.nix";
    mcp-nixos = {
      url = "github:utensils/mcp-nixos";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    home-manager.url = "github:nix-community/home-manager/release-26.05";
    home-manager.inputs.nixpkgs.follows = "nixpkgs";

    skills.url = "git+ssh://forgejo@ssh.git.hugo-berendi.de/hugo-berendi/skills.git";
    skills.inputs.nixpkgs.follows = "nixpkgs";

    # {{{ Hyprland
    hyprland = {
      url = "github:hyprwm/Hyprland";
      inputs.nixpkgs.follows = "nixpkgs-unstable";
    };

    pyprland = {
      url = "github:hyprland-community/pyprland";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # }}}

    # {{{ Nix-related tooling
    nixarr = {
      url = "github:rasmus-kirk/nixarr";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    # {{{ Storage
    impermanence.url = "github:nix-community/impermanence";
    impermanence.inputs.nixpkgs.follows = "nixpkgs";

    disko.url = "github:nix-community/disko";
    disko.inputs.nixpkgs.follows = "nixpkgs";

    nix-index-database.url = "github:Mic92/nix-index-database";
    nix-index-database.inputs.nixpkgs.follows = "nixpkgs";
    # }}}

    sops-nix.url = "github:Mic92/sops-nix";
    sops-nix.inputs.nixpkgs.follows = "nixpkgs";

    # }}}
    # {{{ Standalone software
    # {{{ nvf
    nvf = {
      url = "github:NotAShelf/nvf";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # }}}

    nix-flatpak.url = "github:gmodena/nix-flatpak";

    spicetify-nix.url = "github:Gerg-L/spicetify-nix";
    spicetify-nix.inputs.nixpkgs.follows = "nixpkgs";
    # }}}
    # {{{ Theming
    stylix.url = "github:nix-community/stylix/release-26.05";
    stylix.inputs.nixpkgs.follows = "nixpkgs";

    rose-pine-hyprcursor.url = "github:ndom91/rose-pine-hyprcursor";
    rose-pine-hyprcursor.inputs.nixpkgs.follows = "nixpkgs";

    nixcord = {
      url = "github:kaylorben/nixcord";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    # }}}

    playit-nixos-module = {
      url = "github:pedorich-n/playit-nixos-module";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    nixos-wsl.url = "github:nix-community/NixOS-WSL/main";
    nixos-wsl.inputs.nixpkgs.follows = "nixpkgs";
  };

  outputs = inputs @ {
    self,
    flake-parts,
    ...
  }: let
    # {{{ Nixpkgs instances
    # Hosts get allowUnfree from common/nixpkgs.nix, but that is a nixos module
    # and so reaches neither the flake's own package outputs nor the unstable
    # instance passed around as `upkgs`. flake-parts hands out
    # nixpkgs.legacyPackages, which carries no config at all, so `nix flake
    # check` refused to evaluate packages.chatgpt for being unfree and took CI
    # down with it.
    nixpkgsConfig = {allowUnfree = true;};

    mkPkgs = input: system:
      import input {
        inherit system;
        config = nixpkgsConfig;
      };
    # }}}
  in
    flake-parts.lib.mkFlake {inherit inputs;} {
      systems = ["x86_64-linux"];

      imports = [];

      flake = {
        overlays = import ./overlays;
        nixosModules = import ./modules/nixos // import ./modules/common;
        homeModules = import ./modules/home-manager // import ./modules/common;

        nixosConfigurations = let
          mkHost = import ./lib/mk-host.nix {inherit inputs self mkPkgs;};
        in
          inputs.nixpkgs.lib.genAttrs ["amaterasu" "tsukuyomi" "inari" "iso" "wsl-work" "ebisu"] (hostname: mkHost {inherit hostname;});
      };

      perSystem = {
        pkgs,
        system,
        ...
      }: let
        upkgs = mkPkgs inputs.nixpkgs-unstable system;
        myPkgs = import ./pkgs {
          inherit pkgs upkgs;
          disko = inputs.disko.packages.${system}.disko;
        };

        specialArgs = {
          inherit inputs;
          outputs = self;
          inherit upkgs;
        };

        dnsPackages = (import ./dns/implementation) {
          inherit pkgs;
          extraModules = [./dns/config/common.nix];
          octodnsConfig = ./dns/config/octodns.yaml;
          nixosConfigurations = builtins.removeAttrs self.nixosConfigurations ["iso"];
        };

        # docs/options.md, generated from every yomi.* option declaration.
        optionsDoc = import ./docs/options.nix {inherit pkgs self;};
      in {
        # Replaces flake-parts' default of nixpkgs.legacyPackages, which is
        # instantiated without any config, so packages.chatgpt could not be
        # evaluated at all.
        _module.args.pkgs = mkPkgs inputs.nixpkgs system;

        packages = myPkgs // dnsPackages // {options-doc = optionsDoc;};

        devShells = import ./devshells (
          {
            inherit pkgs;
          }
          // specialArgs
        );

        checks = import ./checks {inherit self pkgs myPkgs dnsPackages optionsDoc;};

        formatter = pkgs.alejandra;
      };
    };
}
