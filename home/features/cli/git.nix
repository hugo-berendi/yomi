{
  lib,
  pkgs,
  config,
  osConfig,
  ...
}: let
  enrolled = osConfig.yomi.fleetSecrets.enable;
in {
  home.packages = [pkgs.josh]; # Just One Single History

  # https://github.com/lilyinstarlight/foosteros/blob/main/config/base.nix#L163
  programs.git = {
    enable = true;
    package = pkgs.gitFull;

    # {{{ Globally ignored files
    ignores = [
      # Syncthing
      ".stfolder"
      ".stversions"

      # Direnv
      ".direnv"
      ".envrc"
    ];
    # }}}

    settings = {
      user = {
        name = "hugo-berendi";
        email = config.yomi.pilot.gitEmail;
      };

      alias = {
        # Print history nicely
        graph = "log --decorate --oneline --graph";

        # Print last commit's hash
        hash = "log -1 --format='%H'";

        # Count the number of commits
        count = "rev-list --count --all";

        # Pull with rebase enabled
        rp = "pull --rebase";
      };
      # }}}

      github.user = config.yomi.pilot.githubUser;
      hub.protocol = "ssh";
      core.editor = "nvim";
      init.defaultBranch = "main";
      rebase.autoStash = true;

      push.default = "current";
      push.autoSetupRemote = true;

      #  {{{ URL rewriting
      url."git@github.com:".insteadOf = [
        # Normalize GitHub URLs to SSH to avoid authentication issues with HTTPS.
        "https://github.com/"
        # Allows typing `git clone github:owner/repo`.
        "github:"
      ];
      #  }}}

      # {{{ Signing
      # The signing subkey is only on the YubiKey, so hosts without it
      # (inari, wsl) would fail every commit if signing were on. Hosts that
      # have the card turn it on (home/amaterasu.nix).
      gpg.format = "openpgp";
      user.signingkey = config.yomi.pilot.gpgKey;
      commit.gpgsign = lib.mkDefault false;
      tag.gpgsign = lib.mkDefault false;
      # }}}
    };
  };

  # {{{ Github cli
  programs.gh = {
    enable = true;
    settings.git_protocol = "ssh";
  };

  # Rendering gh's credential file authenticates the pilot's CLI in terminal,
  # desktop, and systemd sessions.
  # The rendered file is read-only on purpose: the login is declarative, so
  # `gh auth login`/`logout` are meant to fail rather than silently diverge.
  sops.templates."gh-hosts.yml" = lib.mkIf enrolled {
    content = builtins.toJSON {
      "github.com" = {
        user = config.yomi.pilot.githubUser;
        oauth_token = config.sops.placeholder.GITHUB_TOKEN;
        git_protocol = "ssh";
        users.${config.yomi.pilot.githubUser}.oauth_token = config.sops.placeholder.GITHUB_TOKEN;
      };
    };
  };

  xdg.configFile."gh/hosts.yml" = lib.mkIf enrolled {
    source = config.lib.file.mkOutOfStoreSymlink config.sops.templates."gh-hosts.yml".path;
  };

  programs.delta = {
    enable = true;
    options = {};
    enableGitIntegration = true;
  }; # }}}

  sops.secrets.GITHUB_TOKEN = lib.mkIf enrolled {sopsFile = ./ai/secrets.yaml;};

  # Nix reads this at runtime. The Home Manager file in the store holds only
  # the path to the SOPS template, which may be absent before secrets load.
  sops.templates."nix-github.conf" = lib.mkIf enrolled {
    content = "extra-access-tokens = github.com=${config.sops.placeholder.GITHUB_TOKEN}\n";
    mode = "0600";
  };
  xdg.configFile."nix/nix.conf" = lib.mkIf enrolled {
    text = "!include ${config.sops.templates."nix-github.conf".path}\n";
  };

  # New shells can still inherit the old exports from a running session.
  programs.bash.initExtra = lib.mkIf enrolled ''
    unset GH_TOKEN
    if [[ -v NIX_CONFIG ]]; then
      clean_nix_config=
      while IFS= read -r nix_config_line; do
        if [[ ! $nix_config_line =~ ^[[:space:]]*(extra-)?access-tokens[[:space:]]*= ]]; then
          clean_nix_config+="$nix_config_line"$'\n'
        fi
      done <<< "$NIX_CONFIG"
      export NIX_CONFIG="$clean_nix_config"
      unset clean_nix_config nix_config_line
    fi
  '';
  programs.fish.interactiveShellInit = lib.mkIf enrolled ''
    set -e GH_TOKEN
    if set -q NIX_CONFIG
      set -gx NIX_CONFIG "$(string replace -ra '(?m)^[^\S\n]*(extra-)?access-tokens[^\S\n]*=[^\n]*(\n|$)' "" -- "$NIX_CONFIG")"
    end
  '';

  home.shellAliases.ghub = lib.mkIf enrolled "gh";
}
