{
  pkgs,
  config,
  lib,
  inputs,
  osConfig ? null,
  ...
}: let
  opencodePackage = inputs.llm-agents.packages.${pkgs.stdenv.hostPlatform.system}.opencode;
  opencodeExe = lib.getExe opencodePackage;
  cfg = config.yomi.ai.mcp;
  cfgRemote = config.yomi.ai.mcpRemote;
  opencodePort =
    if osConfig != null && osConfig ? yomi && osConfig.yomi ? ports && osConfig.yomi.ports ? opencode
    then osConfig.yomi.ports.opencode
    else 8487;
  opencodeAttachUrl = "http://127.0.0.1:${toString opencodePort}";
  opencodeRuntimePath = lib.makeBinPath (with pkgs; [
    bash
    coreutils
    findutils
    gnugrep
    gnused
    gawk
    which
    git
    just
    nix
    openssh
    util-linux
    procps
    ripgrep
    fzf
    systemd
  ]);
  stylixScheme = config.lib.stylix.colors.scheme;

  opencodeTheme =
    if lib.hasPrefix "catppuccin" stylixScheme
    then "catppuccin"
    else if lib.hasPrefix "gruvbox" stylixScheme
    then "gruvbox"
    else if lib.hasPrefix "nord" stylixScheme
    then "nord"
    else "system";

  toOpencodeMcp = name: value: {
    ${name} = {
      type = "local";
      # Native reasoning needs no external tool. Keep persistent memory opt-in
      # so a second store cannot silently diverge from T3's project memories.
      enabled = !builtins.elem name ["memory" "sequential-thinking"];
      command = [value.command] ++ value.args;
    };
  };

  toOpencodeRemoteMcp = name: value: {
    ${name} = {
      type = "remote";
      enabled = true;
      inherit (value) url;
    };
  };

  mcpServers =
    lib.foldl' (acc: name: acc // toOpencodeMcp name cfg.${name}) {} (builtins.attrNames cfg)
    // lib.foldl' (acc: name: acc // toOpencodeRemoteMcp name cfgRemote.${name}) {} (builtins.attrNames cfgRemote);

  # {{{ Formatter Packages
  formatterPackages = with pkgs; [
    alejandra
    stylua
    prettierd
    biome
    ruff
    rustfmt
    gofumpt
    yamlfmt
    taplo
    shfmt
  ];
  # }}}
in {
  imports = [
    ./permissions.nix
    ./compaction.nix
    ./formatters.nix
    ./commands.nix
    ./watcher.nix
    ./foundry.nix
  ];

  home.packages = formatterPackages;
  programs.opencode = {
    enable = true;
    package = opencodePackage;

    settings = {
      model = config.yomi.ai.models.opencode.main;

      # Keep V1's approval before reading outside a project.
      permission.external_directory = "ask";

      # {{{ MCP Servers
      mcp = mcpServers;
      # }}}
    };

    # OpenCode 2 writes its own cli.json.
    mutableSettings = true;
    cli.theme.name = opencodeTheme;
  };

  yomi.persistence.at.state.apps.opencode.directories = [
    "${config.home.homeDirectory}/.local/share/opencode"
    "${config.xdg.configHome}/opencode"
  ];

  systemd.user.services.opencode-web = {
    Unit = {
      Description = "OpenCode Web Server";
      After = ["network.target"];
    };
    Service = {
      # Share a private password with T3 without putting it in the Nix store.
      # V2 prints its pairing password on stdout; keep that out of the journal.
      StandardOutput = "null";
      # T3 writes the file; a host without T3 runs the server without it.
      EnvironmentFile = "-${config.home.homeDirectory}/.t3/opencode-server.env";
      Environment = [
        "PATH=${opencodeRuntimePath}:${config.home.profileDirectory}/bin:/run/current-system/sw/bin:/run/wrappers/bin"
        "OPENCODE_CONFIG=${config.home.sessionVariables.OPENCODE_CONFIG}"
      ];
      ExecStart = "${opencodeExe} serve --hostname 127.0.0.1 --port ${toString opencodePort}";
      Restart = "always";
      RestartSec = 2;
    };
    Install.WantedBy = ["default.target"];
  };

  programs.bash.initExtra = ''
    opencode() {
      if [ "$#" -eq 0 ]; then
        ${opencodeExe} --server ${opencodeAttachUrl}
      else
        ${opencodeExe} "$@"
      fi
    }
  '';

  programs.fish.interactiveShellInit = ''
    function opencode
      if test (count $argv) -eq 0
        ${opencodeExe} --server ${opencodeAttachUrl}
      else
        ${opencodeExe} $argv
      end
    end
  '';
}
