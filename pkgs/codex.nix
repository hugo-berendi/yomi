# Codex as OpenAI publishes it: the static musl package from each release,
# bumped daily by scripts/ci/update-agent-clis.sh. llm-agents builds Codex
# from source and lagged releases by days.
{
  lib,
  stdenvNoCC,
  fetchurl,
  autoPatchelfHook,
  installShellFiles,
}:
stdenvNoCC.mkDerivation (finalAttrs: {
  pname = "codex";
  version = "0.177.1";

  src = fetchurl {
    url = "https://github.com/openai/codex/releases/download/rust-v${finalAttrs.version}/codex-package-x86_64-unknown-linux-musl.tar.gz";
    hash = "sha256-rd3aVOSGpB44twB3HUuw2hodUcx3orV9vQ6/sI8Gq/M=";
  };
  sourceRoot = ".";

  # codex, rg and bwrap are static; only the optional voice helper links glibc.
  nativeBuildInputs = [autoPatchelfHook installShellFiles];

  # Codex finds codex-package.json, rg and bwrap next to its real path, so
  # keep the release layout and only link the entry points.
  installPhase = ''
    runHook preInstall
    mkdir -p $out/libexec/codex $out/bin
    cp -r bin codex-package.json codex-path codex-resources $out/libexec/codex/
    for exe in codex codex-code-mode-host codex-exec-server; do
      ln -s ../libexec/codex/bin/$exe $out/bin/$exe
    done
    installShellCompletion --cmd codex \
      --bash <($out/bin/codex completion bash) \
      --fish <($out/bin/codex completion fish) \
      --zsh <($out/bin/codex completion zsh)
    runHook postInstall
  '';

  meta = {
    description = "OpenAI's coding agent, from the upstream release";
    homepage = "https://github.com/openai/codex";
    license = lib.licenses.asl20;
    mainProgram = "codex";
    platforms = ["x86_64-linux"];
    sourceProvenance = [lib.sourceTypes.binaryNativeCode];
  };
})
