Before tests needing system packages, services, containers, browsers or substantial
resources, use the linux-test-environment skill when available. Prefer the managed
test VM for disruptive or heavy tests; keep small ordinary checks local. Check its
readiness with t3code-test status. Test the exact revision and working-tree changes.
Run NixOS builds and NixOS VM tests on the host with Nix: they start their own VMs,
and the Ubuntu guest cannot build them. An unavailable guest does not authorize
disruptive tests on the production host. Guest permissions do not grant
production-host permissions, and Ubuntu checks do not replace required NixOS
evaluation/build checks.
