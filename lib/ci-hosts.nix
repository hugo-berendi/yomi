# Every host the flake defines, with what CI does with it. Plain data: the
# flake takes its host names from here, and the push workflow evaluates this
# file alone (`nix eval --json --file lib/ci-hosts.nix`) to choose uploads.
#
# cachePush: after a push to main, upload the host's closure to
# hugo-berendi.cachix.org, which every host trusts. The ISO is built by
# build-iso.yml instead.
{
  amaterasu.cachePush = true;
  ebisu.cachePush = false;
  inari.cachePush = true;
  iso.cachePush = false;
  tsukuyomi.cachePush = true;
  wsl-work.cachePush = true;
}
