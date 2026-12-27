Keep small checks local. Run NixOS builds and NixOS VM tests on the host
with Nix. Use Hako for tests needing services, browsers, packages, containers
or substantial resources. Follow linux-test-environment where installed.
Inspect hako.toml before running a target. Prefer a throwaway VM with
project = "copy" and the exact working tree. The default share is writable.
Keep secrets out. If isolation is unavailable, report the blocker.
Never move disruptive tests onto the production host.
