{
  bubblewrap,
  coreutils,
  writeShellApplication,
}:
writeShellApplication {
  name = "sandboxed-test";
  runtimeInputs = [bubblewrap coreutils];
  text = builtins.readFile ./sandboxed-test.sh;
}
