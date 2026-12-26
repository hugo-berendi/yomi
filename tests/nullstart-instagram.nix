# The real nullstart-instagram unit (ExecStart and sandbox from the evaluated inari
# configuration) in a VM without network: it reads the pilot's outbox through the
# publisher's group and the YouTube list, cannot change either, obeys STOP, and fails
# without Meta. The posting itself is covered by test_instagram.py.
#   nix build --impure --expr 'let f = builtins.getFlake (toString ./.); c = f.nixosConfigurations.inari; in import ./tests/nullstart-instagram.nix { inherit (c) pkgs config; }'
{
  pkgs,
  config,
}: let
  unit = config.systemd.services.nullstart-instagram;
  pilot = config.yomi.pilot.name;
  outbox = "/var/lib/nullstart-outbox";
  key = pkgs.writeText "instagram-testdaten" (builtins.toJSON {
    token = "x";
    account_id = "1";
  });
  post = pkgs.writeText "post.json" (builtins.toJSON {
    title = "TESTDATEN";
    description = "";
    tags = [];
    synthetic = false;
  });
  youtube = pkgs.writeText "published.json" (builtins.toJSON {
    airbag = {
      state = "published";
      visibility = "public";
      at = "${config.yomi.nullstart-publish.startDate}T18:00:00+01:00";
    };
  });
in
  pkgs.testers.runNixOSTest {
    name = "nullstart-instagram";
    nodes.machine = {
      virtualisation.vlans = [];
      networking.useDHCP = false;
      users.users = {
        inherit (config.users.users) nullstart-publish nullstart-instagram;
        ${pilot} = {
          isNormalUser = true;
          group = "users";
        };
      };
      users.groups = {
        nullstart-publish = {};
        nullstart-instagram = {};
      };
      systemd.tmpfiles.rules = [
        "d ${outbox} 2750 ${pilot} nullstart-publish"
        "d /var/lib/nullstart-publish 0755 nullstart-publish nullstart-publish"
      ];
      systemd.services.nullstart-instagram = {
        inherit (unit) description environment;
        serviceConfig = unit.serviceConfig // {LoadCredential = "instagram:/run/instagram";};
      };
    };
    testScript = ''
      unit = "nullstart-instagram"

      def journal():
          return machine.succeed(f"journalctl -u {unit} -o cat")

      machine.wait_for_unit("multi-user.target")
      machine.succeed("date -s '${config.yomi.nullstart-publish.startDate} 19:00'")
      machine.succeed("install -m 0400 ${key} /run/instagram")
      machine.succeed("install -m 0644 ${youtube} /var/lib/nullstart-publish/published.json")
      machine.succeed("head -c 300000 /dev/urandom > /tmp/film.mp4; chmod 644 /tmp/film.mp4")
      machine.succeed(
          "runuser -u ${pilot} -- ${pkgs.python3}/bin/python3 ${../hosts/nixos/inari/services/nullstart-publish/publish.py}"
          " queue airbag /tmp/film.mp4 ${post} --outbox ${outbox}"
      )

      with subtest("STOP ends the run before any request"):
          machine.succeed("runuser -u ${pilot} -- touch ${outbox}/STOP")
          machine.succeed(f"systemctl start {unit}")
          assert "stopped by the STOP file" in journal(), journal()

      with subtest("the unit reads and checks the film, then fails without Meta"):
          machine.succeed("runuser -u ${pilot} -- rm ${outbox}/STOP")
          machine.fail(f"systemctl start {unit}")
          assert "Instagram: 0 unknown" in journal(), journal()
          machine.succeed("test ! -e /var/lib/nullstart-instagram/ledger.json")
          machine.fail(f"runuser -u {unit} -- touch ${outbox}/airbag/x")
    '';
  }
