# Read-only Proton Mail Bridge access over MCP for the assistant. The server
# is small enough to keep here, on top of nixpkgs' mcp and imap-tools.
{
  lib,
  python3,
  writeShellApplication,
}: let
  python = python3.withPackages (p: [p.mcp p.imap-tools]);
  source = builtins.path {
    path = ./.;
    # Only the server is built into the package; package.nix and the tests
    # change without rebuilding it.
    filter = path: _: baseNameOf path == "server.py" || path == toString ./.;
    name = "yomi-mail-mcp";
  };
in
  writeShellApplication {
    name = "mail-mcp";
    runtimeInputs = [];
    text = ''exec ${lib.getExe python} ${source}/server.py "$@"'';
  }
