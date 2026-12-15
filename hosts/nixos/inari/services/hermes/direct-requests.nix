# Which of Hugo's direct requests Ciel may carry out without a second prompt.
# The proof lives in plugin/direct.py; workflows.nix passes these settings to
# the plugin. Imported from default.nix.
{lib, ...}: {
  options.yomi.ciel.directRequests = {
    enable =
      lib.mkEnableOption "calendar entries Hugo asks for in his own words in the DM without a second prompt"
      // {default = true;};
    calendars = lib.mkOption {
      type = lib.types.listOf (lib.types.strMatching "[A-Za-z0-9._-]+");
      # radicale/default.nix: "general". The others (concerts, series,
      # programming) are filled by their own routines and keep the prompt.
      default = ["dd967f56-e6d7-572f-06ab-60142b423e22"];
      description = "Radicale collection ids (the last path segment) a direct request may write to.";
    };
    windowMinutes = lib.mkOption {
      type = lib.types.ints.between 1 30;
      default = 10;
      description = "How long after Hugo's message its turn may still use it.";
    };
    maxCalls = lib.mkOption {
      type = lib.types.ints.between 1 5;
      default = 3;
      description = "Exempted calls per message (\"Zahnarzt Dienstag 10 Uhr und Friseur Freitag 15 Uhr\" makes two).";
    };
  };
}
