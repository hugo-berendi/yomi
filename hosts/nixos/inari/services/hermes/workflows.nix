# Ciel's assistant workflows: the activity timeline, one-off approvals, the Bot
# Screen browser and teaching by demonstration. The logic is the `ciel` Hermes
# plugin in ./plugin; Hermes itself supplies the screen (Xvnc + Xfce with
# Watch / Take over / Hand back in the web app), kanban, cron and /approve.
# Imported from default.nix.
{
  config,
  lib,
  pkgs,
  ...
}: let
  hugo = "@kamachi:${config.yomi.web.at.matrix.host}";
  direct = config.yomi.ciel.directRequests;
  hasTodoist = import ../../lib/has-secret.nix "hermes_todoist_token";
  openai = config.yomi.ciel.openai.enable;
  # Only the plugin's runtime files; editing Nix files or tests leaves it alone.
  source = builtins.path {
    path = ./plugin;
    name = "hermes-plugin-ciel-source";
    filter = path: _: let
      name = baseNameOf path;
    in
      lib.hasSuffix ".py" name && !lib.hasPrefix "test_" name || name == "recorder.js";
  };
  manifest = pkgs.writeText "plugin.yaml" (builtins.toJSON {
    name = "ciel";
    version = "1";
    description = "Activity timeline, one-off approvals, Bot Screen browser gate and teaching by demonstration";
    provides_tools = ["day_openings" "service_health" "personal_tasks" "activity_timeline" "activity_result" "commitment_track" "demo_replay"];
    provides_hooks = ["pre_tool_call" "post_tool_call" "pre_gateway_dispatch" "post_gateway_admission"];
  });
  pluginConfig = pkgs.writeText "config.json" (builtins.toJSON {
    trusted_requesters = [hugo];
    timezone = config.time.timeZone;
    gatus_url = "http://127.0.0.1:${toString config.yomi.ports.gatus}/api/v1/endpoints/statuses";
    approval_minutes = 60;
    fallback_minutes = 60;
    # Tools whose effects reach outside Hermes run once per grant. T3 can run
    # anything on inari and n8n workflows send and write elsewhere, so a
    # prompt injected through mail or a web page must not start them.
    # Paid OpenAI tools that take a file, a recording or free text
    # (openai.nix) run once per grant; the sha256 in their arguments binds the
    # grant to that content. Public news, search and the synthetic experiment
    # only spend from their capped budgets.
    gated_tools = ["todoist_shared_change" "mcp__calendar__*" "mcp__t3__*" "mcp__n8n__*" "send_message" "demo_replay"] ++ lib.optional openai "mcp__openai__*";
    # Routine T3 coding without a grant (plugin/routine.py): new worktrees,
    # these runtime modes and these providers only, whose mapping was checked
    # in T3 0.1.x: Codex workspaceWrite sandbox with escalations asked of the
    # user, Claude acceptEdits. "auto" lets a model approve escalations.
    routine_t3 = {
      runtime_modes = ["auto-accept-edits" "approval-required"];
      providers = ["codex" "claudeAgent"];
      launches_per_hour = 6;
    };
    # Calls Hugo asked for in his own words in the DM (plugin/direct.py).
    direct_requests = {
      inherit (direct) enable;
      window_minutes = direct.windowMinutes;
      max_calls = direct.maxCalls;
      tools.mcp__calendar__create_event = {
        check = "calendar_create";
        inherit (direct) calendars;
        timezone = config.time.timeZone;
        # No description, categories, recurrence, alarms or status: they
        # cannot be read off a short request, so they keep the prompt.
        fields = ["calendar_id" "summary" "start" "end" "timezone" "location"];
      };
    };
    # Whole words only: "thread_launch" contains "read".
    ungated_tools =
      ["mcp__calendar__list_*" "mcp__calendar__get_*" "mcp__calendar__search_*"]
      ++ lib.concatMap (verb: ["mcp__t3__*_${verb}" "mcp__t3__${verb}_*"]) ["list" "read" "status" "search" "capabilities" "links"]
      ++ lib.optionals openai (map (tool: "mcp__openai__${tool}") ["budget_status" "news_digest" "semantic_search" "experiment_run"]);
  });
  # The directory layout extraPlugins links into $HERMES_HOME/plugins.
  plugin = pkgs.runCommand "ciel" {} ''
    mkdir $out
    cp ${source}/* $out/
    cp ${manifest} $out/plugin.yaml
    cp ${pluginConfig} $out/config.json
  '';
in {
  sops.secrets.hermes_todoist_token = lib.mkIf hasTodoist {sopsFile = ../../secrets.yaml;};
  sops.templates."hermes.env".content = lib.mkIf hasTodoist ''
    CIEL_TODOIST_TOKEN=${config.sops.placeholder.hermes_todoist_token}
  '';
  warnings = lib.optional (!hasTodoist) "Ciel uses local commitments only until hermes_todoist_token is in Inari's secrets.yaml.";

  services.hermes-agent = {
    extraPlugins = [plugin];

    settings = {
      plugins.entries.ciel = {
        mcp_allowlist = ["calendar"];
        # /grant is a slash command. Hermes otherwise never gives the waiting
        # assistant a turn to retry the approved call.
        allow_gateway_injection = true;
      };
      # Bot Screen: Hermes' own headless Xfce desktop on the gateway host,
      # watched and taken over from the web app (hermes-app.nix), behind
      # Pocket ID and on the LAN only. While Hugo holds control, the browser
      # tools answer human_has_control. Its browser profile lives in
      # $HERMES_HOME/bot-desktop/browser-profile: a fresh profile, never one
      # of Hugo's, kept across restarts with the rest of the state.
      bot_desktop = {
        auto_start = true;
        placement = "gateway";
      };
      browser = {
        headed = true;
        executable_path = lib.getExe pkgs.chromium;
        use_real_profile = false;
        cdp_url = "";
      };
    };

    # What tools/bot_desktop/runtime.py REQUIRED_BINARIES execs, plus a
    # Chromium that opens a window on the screen (bot_desktop/browser.py
    # refuses a headless-shell build).
    extraPackages = with pkgs; [
      tigervnc
      xfwm4
      xfce4-panel
      xfdesktop
      xfce4-settings
      dbus
      xauth
      xdpyinfo
      setxkbmap
      xprop
      xsetroot
      xset
      chromium
    ];
  };

  # Hermes imports plugins at start, and activation only swaps the symlink.
  systemd.services = lib.genAttrs ["hermes-agent" "hermes-backend"] (_: {
    restartTriggers = [plugin];
  });

  # Chromium and Xfce render nothing legible without a font.
  fonts.packages = [pkgs.dejavu_fonts];
}
