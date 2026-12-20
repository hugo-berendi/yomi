Use linux-test-environment before tests needing packages, services, browsers,
containers or substantial resources. Check t3code-test status. Keep small
checks local and heavy tests in the managed VM on the exact working tree.
Guest access or downtime never authorizes disruptive production tests.
Run NixOS builds and NixOS VM tests on the host with Nix.
