{pkgs}:
pkgs.runCommand "yomi-recover-unit-tests" {
  nativeBuildInputs = [pkgs.python3 pkgs.age pkgs.zstd pkgs.openssh pkgs.gnutar];
} ''
  python3 ${./recover-tool.py} ${../pkgs/yomi-recover/recover.py}
  python3 ${./recover-guards.py} ${../pkgs/yomi-recover/recover.py}
  touch "$out"
''
