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
  services.hermes-agent = {
    # Matrix voice bubbles: duration and waveform for sent audio, and
    # decoding of received voice messages for transcription.
    extraPackages = [pkgs.ffmpeg-headless];
    # SearXNG listens only inside the Mullvad namespace (searxng/default.nix),
    # so searches leave through the tunnel, not the home IP.
    environment.SEARXNG_URL = searxng;
    settings = {
      timezone = config.time.timeZone;

      # Female, and one voice for German and English alike: the multilingual
      # Seraphina switches language with the text. Edge TTS sends the reply
      # text to Microsoft; the local engines bundled here have no German
      # voice of comparable quality.
      tts = {
        provider = "edge";
        edge.voice = "de-DE-SeraphinaMultilingualNeural";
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

      # The Matrix DM never resets; summarise it after half an hour of quiet
      # so the next message does not carry the whole day.
      compression.idle_compact_after_seconds = 1800;
    };
  };
}
