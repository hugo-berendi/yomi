# Doist's official Todoist MCP server (stdio; reads TODOIST_API_KEY). The
# repository was called todoist-ai before it became todoist-mcp.
{
  buildNpmPackage,
  fetchFromGitHub,
}:
buildNpmPackage (finalAttrs: {
  pname = "todoist-mcp";
  version = "9.0.0";
  src = fetchFromGitHub {
    owner = "Doist";
    repo = "todoist-mcp";
    tag = "v${finalAttrs.version}";
    hash = "sha256-BESPhX5D2czInhGaReLm8kXkfpinDpjCpILXNFvg+I8=";
  };
  npmDepsHash = "sha256-99oJJbXAHhwDmsoAviZL96zh7wjlV3VtAJDveNLDw6M=";
  meta.mainProgram = "todoist-mcp";
})
