# The real nullstart-publish unit (ExecStart and sandbox from the evaluated
# inari configuration) in a VM without network: the pilot queues a film without
# root, the publisher can read it and its login but not change them, STOP stops
# it, and a failed login fails the unit. The upload itself is covered by
# test_publish.py.
#   nix build --impure --expr 'let f = builtins.getFlake (toString ./.); c = f.nixosConfigurations.inari.extendModules { modules = [{ yomi.nullstart-publish = { enable = true; startDate = "2026-12-24"; }; }]; }; in import ./tests/nullstart-publish.nix { pkgs = c.pkgs; config = c.config; }'
{
  pkgs,
  config,
}: let
  unit = config.systemd.services.nullstart-publish;
  pilot = config.yomi.pilot.name;
  outbox = "/var/lib/nullstart-outbox";
  key = pkgs.writeText "youtube-testdaten" (builtins.toJSON {
    client_id = "x";
    client_secret = "x";
    refresh_token = "x";
  });
  post = pkgs.writeText "post.json" (builtins.toJSON {
    title = "TESTDATEN";
    description = "";
    tags = [];
    synthetic = false;
  });
in
  pkgs.testers.runNixOSTest {
    name = "nullstart-publish";
    nodes.machine = {
      virtualisation.vlans = [];
      networking.useDHCP = false;
      users.users = {
        inherit (config.users.users) nullstart-publish;
        ${pilot} = {
          isNormalUser = true;
          group = "users";
        };
      };
      users.groups.nullstart-publish = {};
      systemd.tmpfiles.rules = ["d ${outbox} 2750 ${pilot} nullstart-publish"];
      systemd.services.nullstart-publish = {
        inherit (unit) description environment;
        serviceConfig = unit.serviceConfig // {LoadCredential = "youtube:/run/youtube";};
      };
    };
    testScript = ''
      unit = "nullstart-publish"

      def journal():
          return machine.succeed(f"journalctl -u {unit} -o cat")

      machine.wait_for_unit("multi-user.target")
      # root only, as sops-nix leaves it
      machine.succeed("install -m 0400 ${key} /run/youtube")

      with subtest("the pilot queues a film without root"):
          machine.succeed("head -c 300000 /dev/urandom > /tmp/film.mp4; chmod 644 /tmp/film.mp4")
          machine.succeed(
              "runuser -u ${pilot} -- ${pkgs.python3}/bin/python3 ${../hosts/nixos/inari/services/nullstart-publish/publish.py}"
              " queue airbag /tmp/film.mp4 ${post} --outbox ${outbox}"
          )
          machine.succeed(f"runuser -u {unit} -- cmp ${outbox}/airbag/film.mp4 /tmp/film.mp4")
          machine.fail(f"runuser -u {unit} -- touch ${outbox}/airbag/x")

      with subtest("STOP ends the run before any request"):
          machine.succeed("runuser -u ${pilot} -- touch ${outbox}/STOP")
          machine.succeed(f"systemctl start {unit}")
          assert "stopped by the STOP file" in journal(), journal()

      with subtest("without a login the unit fails and posts nothing"):
          machine.succeed("runuser -u ${pilot} -- rm ${outbox}/STOP")
          machine.fail(f"systemctl start {unit}")
          assert "login refused (0 unknown)" in journal(), journal()
          machine.succeed("test ! -e /var/lib/nullstart-publish/ledger.json")
    '';
  }
