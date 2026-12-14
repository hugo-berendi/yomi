{pkgs}:
pkgs.runCommand "yomi-installer-checks" {
  nativeBuildInputs = [pkgs.python3 pkgs.bash pkgs.coreutils pkgs.openssh pkgs.age];
} ''
  python3 ${./installer.py} ${../scripts/recovery/live.sh}
  python3 ${./installer-keys.py} ${../scripts/recovery/kagutsuchi.sh} ${../justfile}
  echo 'Installer argument, key, failure and cleanup checks passed' > "$out"
''
