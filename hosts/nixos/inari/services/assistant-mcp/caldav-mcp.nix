# CalDAV over MCP for the assistant. Chosen because it is tested against
# Radicale in its CI and expands recurring events itself instead of trusting
# the server.
{
  buildNpmPackage,
  fetchFromGitHub,
}:
buildNpmPackage (finalAttrs: {
  pname = "caldav-mcp";
  version = "0.2.1";
  src = fetchFromGitHub {
    owner = "ni-c";
    repo = "caldav-mcp";
    tag = "v${finalAttrs.version}";
    hash = "sha256-UfWJfkqXrxFV69KngXz1vkyRnyyReZVUn5MN31lWSe0=";
  };
  npmDepsHash = "sha256-/qr+GjVlO6JT1gTsx/ngYi9dr9Tgh8BWwavl2YQxcGE=";
  meta.mainProgram = "caldav-mcp";
})
