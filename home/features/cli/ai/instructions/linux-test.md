Keep small checks local. Run NixOS builds and NixOS VM tests on the host
with Nix. For tests needing services, browsers, packages, containers or
substantial resources, use linux-test-environment where installed. Check
`t3code-test status` and use the managed VM with the exact working tree.
Guest downtime never authorizes disruptive production tests.
