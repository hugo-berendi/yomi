# Claude Code's latest release on llm-agents' wrapper (auto-updater off,
# sandbox tools on PATH), bumped daily by scripts/ci/update-agent-clis.sh.
# llm-agents itself lagged releases by days.
{
  claude-code,
  fetchurl,
}: let
  version = "2.1.346";
in
  claude-code.overrideAttrs {
    inherit version;
    src = fetchurl {
      url = "https://storage.googleapis.com/claude-code-dist-86c565f3-f756-42ad-8dfa-d59b1c096819/claude-code-releases/${version}/linux-x64/claude";
      # platforms.linux-x64.checksum in the release's manifest.json
      hash = "sha256-t2377RtzdRpUhbuNROoVMlhUkJrIIBCncUO2IQwiDQY=";
    };
  }
