# sandboxed-test in a VM, as an ordinary user with a T3 worktree: what a
# command inside can reach, and that the host checkout stays unchanged.
# (A Nix build sandbox cannot nest bubblewrap, so this needs a VM.)
{pkgs}: let
  sandboxedTest = pkgs.callPackage ../home/features/cli/ai/sandboxed-test/package.nix {};
  probe = ../home/features/cli/ai/sandboxed-test/probe.py;
  python = pkgs.python3;
in
  pkgs.testers.runNixOSTest {
    name = "sandboxed-test";
    nodes.machine = {
      users.users.pilot = {
        isNormalUser = true;
        uid = 1001;
      };
      environment.systemPackages = [sandboxedTest pkgs.git python];
      # Stand-ins for what must stay out of reach.
      systemd.tmpfiles.rules = [
        "d /run/secrets 0755 root root -"
        "f /run/secrets/token 0644 root root - not-for-tests"
      ];
    };
    testScript = ''
      import json
      import shlex

      def as_pilot(cmd, check=True):
          full = "su - pilot -c " + shlex.quote(cmd)
          return machine.succeed(full) if check else machine.execute(full)

      machine.wait_for_unit("multi-user.target")
      wt = "/home/pilot/.t3/worktrees/repo/feature"
      as_pilot(f"mkdir -p {wt} ~/.ssh ~/.config/sops && echo key > ~/.ssh/id && git -C {wt} init -q")
      as_pilot(f"cp ${probe} {wt}/probe.py")

      with subtest("inside: offline, no secrets, no host paths, empty environment"):
          out = as_pilot(f"cd {wt} && MARKER=leak ANTHROPIC_AUTH_TOKEN=leak sandboxed-test ${python}/bin/python3 probe.py /home/pilot MARKER")
          r = json.loads(out)
          print(out)
          assert r["write_worktree"] == "ok", r
          assert r["loopback_server"] == "ok", r
          for key in ("connect_public", "resolve_dns", "nested_userns", "nix_daemon_socket", "user_bus"):
              assert r[key] != "ok", (key, r)
          for path, seen in r["visible"].items():
              assert not seen or path == "/home/pilot", (path, r)
          assert not r["env_marker_present"], r
          assert set(r["env_keys"]) <= {"HOME", "LANG", "PATH", "PWD", "PYTHONNOUSERSITE", "SANDBOXED_TEST", "TERM", "TMPDIR"}, r
          assert r["pids_visible"] <= 3, r

      with subtest("host: nothing written, not even in the worktree"):
          as_pilot(f"cd {wt} && sandboxed-test sh -c 'mkdir .claude && echo {{}} > .claude/settings.local.json && echo x > .mcp.json && echo \"[core] fsmonitor = evil\" >> .git/config && cat .git/config | grep -q evil'")
          as_pilot(f"test ! -e {wt}/.claude && test ! -e {wt}/.mcp.json && ! grep -q evil {wt}/.git/config && test ! -e {wt}/sandbox-probe-output.txt")
          as_pilot("test ! -e /home/pilot/sandbox-probe-escape")

      with subtest("refused outside a worktree, through links, or with a long timeout"):
          for cwd in ("/tmp", "/home/pilot", "/home/pilot/.t3/worktrees", "/home/pilot/.t3/worktrees/repo"):
              status, _ = as_pilot(f"cd {cwd} && sandboxed-test true", check=False)
              assert status == 2, (cwd, status)
          as_pilot("mkdir -p /tmp/elsewhere/x && git -C /tmp/elsewhere/x init -q && ln -s /tmp/elsewhere /home/pilot/.t3/worktrees/linked")
          status, _ = as_pilot("cd /home/pilot/.t3/worktrees/linked/x && sandboxed-test true", check=False)
          assert status == 2, status
          as_pilot("mkdir -p /home/pilot/.t3/worktrees/repo/plain")
          status, _ = as_pilot("cd /home/pilot/.t3/worktrees/repo/plain && sandboxed-test true", check=False)
          assert status == 2, status
          status, _ = as_pilot(f"cd {wt} && SANDBOXED_TEST_TIMEOUT=99999 sandboxed-test true", check=False)
          assert status == 2, status
          status, _ = as_pilot(f"cd {wt} && SANDBOXED_TEST_TIMEOUT=2 sandboxed-test sleep 30", check=False)
          assert status == 124, status

      with subtest("the command's own exit status comes back"):
          status, _ = as_pilot(f"cd {wt} && sandboxed-test sh -c 'exit 7'", check=False)
          assert status == 7, status
    '';
  }
