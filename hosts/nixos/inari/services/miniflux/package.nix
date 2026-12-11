{
  python3,
  runCommand,
  makeWrapper,
}: let
  src = builtins.path {
    path = ./.;
    name = "yomi-news";
    filter = path: _: builtins.elem (baseNameOf path) ["briefing.py" "feeds.py" "test_briefing.py"];
  };
  tests = runCommand "yomi-news-tests" {} ''
    export PYTHONDONTWRITEBYTECODE=1
    ${python3}/bin/python3 -m unittest discover -s ${src} -v
    touch "$out"
  '';
in
  runCommand "yomi-news" {
    nativeBuildInputs = [makeWrapper];
    passthru = {inherit tests;};
  } ''
    makeWrapper ${python3}/bin/python3 $out/bin/yomi-news --add-flags ${src}/briefing.py
  ''
