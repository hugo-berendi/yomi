# Ciel's paid OpenAI tools (news ranking, speech, transcription, PDF
# summaries, embeddings, a synthetic experiment) as the `openai` MCP server.
# Off until `enable`; even then every paid call is refused until `live`, and
# `live` needs a billing hard limit Hugo verified in the OpenAI dashboard.
# Imported from default.nix; the client is ./ciel-openai.
{
  config,
  lib,
  pkgs,
  ...
}: let
  cfg = config.yomi.ciel.openai;
  hermes = config.services.hermes-agent;
  app = pkgs.callPackage ./ciel-openai/package.nix {};
  stateDir = "${hermes.stateDir}/ciel-openai";

  # The file is created on inari from the public recipients (.sops.yaml);
  # key names are plaintext, so their presence is known at evaluation.
  # See ../../lib/has-secret.nix for why a missing key must not be named.
  secretsFile = ./secrets.yaml;
  hasKey = key: builtins.pathExists secretsFile && builtins.match "(.*\n)?${key}:.*" (builtins.readFile secretsFile) != null;
  hasOpenAIKey = hasKey "ciel_openai_api_key";
  hasMinifluxToken = hasKey "ciel_miniflux_token";
  # The secrets are declared only when enabled, so their paths are read only then.

  # Cents. The initial $16 is spent once; $20 a month applies only after
  # `phase = "monthly"` is set, which is the explicit transition. Monthly
  # keeps the initial proportions.
  budgets = {
    initial = {
      news = 600;
      voice = 400;
      docs = 200;
      embedding = 100;
      experiments = 300;
    };
    monthly = {
      news = 750;
      voice = 500;
      docs = 250;
      embedding = 125;
      experiments = 375;
    };
  };
  totals = {
    initial = 1600;
    monthly = 2000;
  };
  microusd = cents: cents * 10000;

  # µ$ per million units (Whisper: per minute), Standard tier, from
  # https://developers.openai.com/api/docs/pricing on 2026-12-15:
  # gpt-6-luna $0.10 / $0.50 per 1M tokens (short context, <= 272K input
  # tokens; the client sends at most 200 KB), tts-1 $15.00 per 1M
  # characters, text-embedding-3-small $0.02 per 1M tokens, Whisper
  # $0.006 per minute. The client refuses these 90 days after this date.
  prices = {
    text_input_per_mtok = 100000;
    text_output_per_mtok = 500000;
    tts_per_mchar = 15000000;
    embed_per_mtok = 20000;
    transcribe_per_minute = 6000;
  };

  settings = pkgs.writeText "ciel-openai.json" (builtins.toJSON {
    inherit (cfg) live phase;
    base_url = "https://api.openai.com/v1";
    budgets_microusd = lib.mapAttrs (phase: b: lib.mapAttrs (_: microusd) b // {total = microusd totals.${phase};}) budgets;
    prices_microusd = prices;
    prices_verified_on = "2026-12-15";
    # No single call may reserve more than $0.50.
    max_call_microusd = 500000;
    models = {
      text = "gpt-6-luna";
      tts = "tts-1";
      transcription = "whisper-1";
      embedding = "text-embedding-3-small";
    };
    state_dir = stateDir;
    inbox = "${stateDir}/inbox";
    key_file =
      if cfg.enable && hasOpenAIKey
      then config.sops.secrets.ciel_openai_api_key.path
      else null;
    billing_hard_limit =
      if cfg.billingHardLimit == null
      then null
      else {
        usd_cents = cfg.billingHardLimit.usdCents;
        inherit (cfg.billingHardLimit) scope;
        verified_on = cfg.billingHardLimit.verifiedOn;
      };
    miniflux = {
      url = "http://127.0.0.1:${toString config.yomi.ports.miniflux}";
      token_file =
        if cfg.enable && hasMinifluxToken
        then config.sops.secrets.ciel_miniflux_token.path
        else null;
      # The public feeds of the daily briefing (miniflux/feeds.py). Entries
      # from any other subscription never leave Miniflux.
      allowed_feeds = [
        "https://www.heise.de/developer/rss/news-atom.xml"
        "https://nixos.org/blog/announcements-rss.xml"
        "https://nodejs.org/en/feed/blog.xml"
        "https://devblogs.microsoft.com/typescript/feed/"
        "https://astro.build/rss.xml"
        "https://feeds.br24.de/rss/nachrichten"
        "https://www.tagesschau.de/xml/rss2"
        "https://www.heise.de/rss/heise-atom.xml"
      ];
    };
  });
in {
  # {{{ Options
  options.yomi.ciel.openai = {
    enable = lib.mkEnableOption "Ciel's budgeted OpenAI tools (refused until `live`)";
    live = lib.mkEnableOption "paid OpenAI requests. Needs `billingHardLimit` and the key in hermes/secrets.yaml";
    phase = lib.mkOption {
      type = lib.types.enum ["initial" "monthly"];
      default = "initial";
      description = "Budget phase: a one-off $16 split 6/4/2/1/3, or $20 per calendar month (UTC). Switching to monthly is the explicit transition.";
    };
    billingHardLimit = lib.mkOption {
      type = lib.types.nullOr (lib.types.submodule {
        options = {
          usdCents = lib.mkOption {
            type = lib.types.ints.positive;
            description = "The hard monthly spend limit enforced in OpenAI, in cents; at most this phase's allocation.";
          };
          scope = lib.mkOption {
            type = lib.types.enum ["project" "api_key"];
            description = "Where \"Enforce a hard limit\" is switched on.";
          };
          verifiedOn = lib.mkOption {
            type = lib.types.strMatching "[0-9]{4}-[0-9]{2}-[0-9]{2}";
            description = "When Hugo checked in the dashboard that the hard limit is enforced.";
          };
        };
      });
      default = null;
      description = "Hugo's record of the OpenAI hard spend limit. Without it no paid request is sent.";
    };
  };
  # }}}

  config = lib.mkMerge [
    {system.build.ciel-openai = {inherit app settings;};}
    (lib.mkIf cfg.enable {
      assertions = [
        {
          assertion = lib.all (phase: lib.foldl' (a: b: a + b) 0 (lib.attrValues budgets.${phase}) == totals.${phase}) ["initial" "monthly"];
          message = "ciel-openai: category budgets do not add up to their phase total.";
        }
        {
          assertion = !cfg.live || cfg.billingHardLimit != null && cfg.billingHardLimit.usdCents <= totals.${cfg.phase};
          message = "yomi.ciel.openai.live needs billingHardLimit, no higher than the ${cfg.phase} allocation of ${toString totals.${cfg.phase}} cents.";
        }
        {
          assertion = !cfg.live || hasOpenAIKey;
          message = "yomi.ciel.openai.live needs ciel_openai_api_key in hosts/nixos/inari/services/hermes/secrets.yaml.";
        }
      ];
      warnings = lib.optional (!hasMinifluxToken) "ciel_miniflux_token is not in hermes/secrets.yaml: Ciel's news_digest refuses until it is.";

      sops.secrets = lib.mkMerge [
        (lib.mkIf hasOpenAIKey {
          ciel_openai_api_key = {
            sopsFile = secretsFile;
            owner = hermes.user;
            mode = "0400";
          };
        })
        (lib.mkIf hasMinifluxToken {
          ciel_miniflux_token = {
            sopsFile = secretsFile;
            owner = hermes.user;
            mode = "0400";
          };
        })
      ];

      # The inbox is where Hugo drops a file or recording for one approved
      # call; setgid so his CLI writes files the service can read.
      systemd.tmpfiles.rules = [
        "d ${stateDir} 2770 ${hermes.user} ${hermes.group} - -"
        "d ${stateDir}/inbox 2770 ${hermes.user} ${hermes.group} - -"
      ];

      services.hermes-agent.mcpServers.openai = {
        command = lib.getExe app;
        args = ["mcp"];
        env.CIEL_OPENAI_CONFIG = "${settings}";
      };
      environment.systemPackages = [
        (pkgs.writeShellScriptBin "ciel-openai" ''CIEL_OPENAI_CONFIG=${settings} exec ${lib.getExe app} "$@"'')
      ];
    })
  ];
}
