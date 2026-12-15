# ciel-openai: Ciel's budgeted OpenAI client, as an MCP server (`mcp`) and a
# CLI (`status`, `news-digest`, `experiment`). Only ciel_openai/*.py is built
# in, so tests, mocks, the n8n template and this file change without a rebuild.
{
  lib,
  python3,
  writeShellApplication,
}: let
  python = python3.withPackages (p: [p.mcp p.pypdf]);
  source = builtins.path {
    path = ./.;
    name = "ciel-openai-source";
    filter = path: type:
      if type == "directory"
      then baseNameOf path == "ciel_openai"
      else baseNameOf (dirOf path) == "ciel_openai" && lib.hasSuffix ".py" path;
  };
in
  writeShellApplication {
    name = "ciel-openai";
    text = ''PYTHONPATH=${source} exec ${lib.getExe python} -P -m ciel_openai "$@"'';
    derivationArgs.passthru = {inherit python;};
  }
