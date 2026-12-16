# How Ciel talks, listens and looks things up: voice, speech recognition,
# web search, cheaper side tasks and upkeep of the one long Matrix chat.
# Imported from default.nix.
{
  config,
  lib,
  pkgs,
  ...
}: let
  searxng = "http://${config.vpnNamespaces.wg.namespaceAddress}:${toString config.yomi.ports.searxng}";
  # Side tasks (compression, titles, vision, approval checks) default to the
  # main model; a small model through the same proxy does them for less of
  # the subscription.
  cheap = {
    provider = "cliproxyapi";
    model = "gpt-6-luna";
  };
in {
  sops.secrets.hermes_gemini_api_key.sopsFile = ../../secrets.yaml;
  sops.templates."hermes.env".content = ''
    GEMINI_API_KEY=${config.sops.placeholder.hermes_gemini_api_key}
  '';

  services.hermes-agent = {
    # Matrix voice bubbles: duration and waveform for sent audio, and
    # decoding of received voice messages for transcription.
    extraPackages = [pkgs.ffmpeg-headless];
    # SearXNG listens only inside the Mullvad namespace (searxng/default.nix),
    # so searches leave through the tunnel, not the home IP.
    environment.SEARXNG_URL = searxng;
    hermesHomeFiles."tts-persona.txt" = ''
      Speak as Ciel: a young woman in her early-to-mid twenties, talking to a good friend in a voice message. Casual, warm, relaxed, a little playful, natural pacing with small pauses and the occasional soft laugh, like real spoken chat, not reading aloud. Native German pronunciation for German, natural fluent English for English.
    '';
    settings = {
      timezone = config.time.timeZone;

      # Gemini TTS on the free tier: Hugo found Edge robotic, will not pay,
      # and chose Leda from samples. The free tier lets Google use the spoken
      # text for training and allows 3 requests a minute; a reply over the
      # limit stays text only. The persona file steers age and tone.
      tts = {
        provider = "gemini";
        gemini = {
          model = "gemini-3.8-flash-tts";
          voice = "Leda";
          persona_prompt_file = "tts-persona.txt";
        };
      };
      # Local faster-whisper; no audio leaves inari. An empty language lets
      # Whisper detect German or English per message. "small" is the
      # smallest model that handles both reliably.
      stt = {
        language = "";
        local.model = "small";
      };

      web.search_backend = "searxng";

      # Vision stays on the main model, which reads photos and documents.
      auxiliary = lib.genAttrs ["compression" "approval" "title_generation" "curator" "memory_query_rewrite"] (_: cheap);

      # No per-tool lines in Matrix: repeated T3 waits and reads drowned the
      # chat. Only tool.started lines go (gateway/run_turn_progress.py);
      # approvals, answers, interim messages, long-running notices and failed
      # background agents still arrive. Other platforms keep their defaults.
      # /verbose cannot override it from chat: it is gated by
      # display.tool_progress_command and would write the Nix-managed config.
      display.platforms.matrix.tool_progress = "off";

      # Ciel's animated avatar in Hermes Desktop. The pet lives in
      # ~/.hermes/pets/ciel (pet.json, spritesheet.png); choosing it with the
      # CLI writes config.yaml, which Nix overwrites on the next switch.
      display.pet = {
        enabled = true;
        slug = "ciel";
      };

      # Gateway lifecycle pings bypass the Berlin schedules on every rebuild.
      # Keep the home room for briefings, replies and actionable failures.
      platforms.matrix.gateway_restart_notification = false;

      # The Matrix DM never resets; summarise it after half an hour of quiet
      # so the next message does not carry the whole day.
      compression.idle_compact_after_seconds = 1800;
    };
  };
}
