{
  config,
  lib,
  ...
}: let
  cfg = config.yomi.restic;
  excludes = lib.concatMap (user: user.yomi.persistence.localBackupExcludes) (lib.attrValues (config.home-manager.users or {}));
  excludesFor = root: lib.filter (path: lib.hasPrefix "${root}/" path) excludes;
  localSet = paths: pruneOpts: exclude: {
    inherit paths pruneOpts;
    initialize = true;
    checkOpts = ["--with-cache" "--read-data-subset=5%"];
    # Skips directories tagged with CACHEDIR.TAG, such as Cargo's target.
    extraBackupArgs = ["--exclude-caches"];
    # .git stays in: a repository can hold commits and stashes no remote has.
    exclude =
      [".direnv" ".stfolder" ".stversions"]
      # Rebuilt from lockfiles.
      ++ ["node_modules" ".pnpm-store" ".venv" "__pycache__"]
      ++ exclude;
  };
  # T3 downloads these again. The rest of ~/.t3, scratch included, can be the
  # only copy of its content.
  t3Caches = map (path: "/persist/state/t3code/home/*/.t3/${path}") ["caches" "userdata/speech/models"];
in {
  yomi.restic.sopsFile = ../secrets.yaml;
  yomi.restic.sets = lib.mkIf cfg.enable {
    data = localSet ["/persist/data"] ["--keep-daily 7" "--keep-weekly 4" "--keep-monthly 12" "--keep-yearly 0"] (excludesFor "/persist/data");
    state = localSet ["/persist/state"] ["--keep-daily 3" "--keep-weekly 1" "--keep-monthly 1" "--keep-yearly 0"] (excludesFor "/persist/state" ++ t3Caches);
  };
}
