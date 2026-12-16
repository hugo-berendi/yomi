"""Exercise the pinned Gemini provider with WAV metadata and legacy PCM replies."""

import base64
import importlib.util
import io
import os
import struct
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from tools import tts_tool

provider_path = os.environ.get("HERMES_TTS_PROVIDER")
if provider_path:
    spec = importlib.util.spec_from_file_location(
        "tools.tts_test_provider", provider_path
    )
    provider = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = provider
    spec.loader.exec_module(provider)
else:
    from speech.synthesis import providers as provider


class GeminiWavTest(unittest.TestCase):
    def generate(self, payload, mime):
        response = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "inlineData": {
                                    "mimeType": mime,
                                    "data": base64.b64encode(payload).decode(),
                                }
                            }
                        ]
                    }
                }
            ]
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "out.wav"
            with (
                patch.object(tts_tool, "_resolve_provider_key", return_value="test"),
                patch.object(
                    provider,
                    "_post_json",
                    return_value=type("Response", (), {"status_code": 200})(),
                ),
                patch.object(
                    provider, "_read_tts_response_json", return_value=response
                ),
            ):
                provider._generate_gemini_tts("A short test.", str(output), {})
            with wave.open(str(output), "rb") as wav:
                return (
                    wav.getframerate(),
                    wav.getnchannels(),
                    wav.getsampwidth(),
                    wav.readframes(wav.getnframes()),
                )

    def test_wav_with_trailing_metadata_is_not_speech(self):
        pcm = struct.pack("<4h", 100, -100, 200, -200)
        stream = io.BytesIO()
        with wave.open(stream, "wb") as wav:
            wav.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
            wav.writeframes(pcm)
        data = bytearray(stream.getvalue())
        data.extend(b"C2PA" + struct.pack("<I", 8) + b"metadata")
        struct.pack_into("<I", data, 4, len(data) - 8)
        self.assertEqual(self.generate(bytes(data), "audio/wav"), (24000, 1, 2, pcm))

    def test_raw_pcm_still_works(self):
        pcm = struct.pack("<4h", -300, 300, -400, 400)
        self.assertEqual(
            self.generate(pcm, "audio/L16;codec=pcm;rate=24000"), (24000, 1, 2, pcm)
        )


if __name__ == "__main__":
    unittest.main()
