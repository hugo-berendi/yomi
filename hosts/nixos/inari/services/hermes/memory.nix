{
  config,
  pkgs,
  ...
}: let
  cfg = config.services.hermes-agent;
  # Community memory provider, not part of Hermes. Reviewed at this sha: it
  # stores facts in a SQLite file under HERMES_HOME and runs no subprocess,
  # eval or pickle. Its only network code (embeddings, rerank) is dormant unless
  # configured, and the settings below pin both off. Re-review before bumping.
  source = pkgs.fetchFromGitHub {
    owner = "itpartypattaya";
    repo = "hermes-plugin-holographic";
    rev = "a5aa0b31745e156fad3f0a847ab020e282e78098";
    hash = "sha256-Ls8EBaKPMeIXC5PamnQOdybwqnr45YzKabyqjLxT43A=";
  };
  pkg = "hermes_holographic";
  # Hermes finds pip-installed memory providers through this entry-point
  # group. The repository root is the package, and dictionaries/ a subpackage.
  plugin = cfg.package.python.pkgs.buildPythonPackage {
    pname = "hermes-plugin-holographic";
    version = "0.37.0";
    pyproject = true;
    src = source;
    build-system = [cfg.package.python.pkgs.setuptools];
    # numpy and snowballstemmer come from Hermes' sealed venv; declaring them
    # here fails the package's plugin/core collision check.
    dontCheckRuntimeDeps = true;
    postPatch = ''
      cat >> pyproject.toml <<'EOF'
      [build-system]
      requires = ["setuptools"]
      build-backend = "setuptools.build_meta"
      [project.entry-points."hermes_agent.memory_providers"]
      holographic = "${pkg}"
      [tool.setuptools]
      packages = ["${pkg}", "${pkg}.dictionaries"]
      [tool.setuptools.package-dir]
      ${pkg} = "."
      "${pkg}.dictionaries" = "dictionaries"
      [tool.setuptools.package-data]
      ${pkg} = ["plugin.yaml"]
      "${pkg}.dictionaries" = ["*.gz"]
      EOF
    '';
    doCheck = false;
  };
in {
  services.hermes-agent = {
    extraPythonPackages = [plugin];
    # MEMORY.md and USER.md stay on; this adds a provider beside them.
    settings = {
      memory.provider = "holographic";
      plugins.hermes-memory-store = {
        embeddings = "off";
        rerank = false;
      };
    };
  };
}
