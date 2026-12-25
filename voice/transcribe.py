#!/usr/bin/env python3
"""Transcribe one audio file locally: transcribe.py FILE."""
import os
import sys
from pathlib import Path

from faster_whisper import WhisperModel
from faster_whisper.audio import decode_audio
from faster_whisper.vad import get_speech_timestamps

# Comma separated language codes to choose between.
LANGUAGES = tuple(c.strip() for c in os.environ.get("VOICE_LANGUAGES", "").split(",") if c.strip()) or ("ru", "de", "en")


def transcribe(path):
    audio = decode_audio(path)
    if not get_speech_timestamps(audio):
        return ""
    model = WhisperModel("small", device="cpu", compute_type="int8", cpu_threads=4,
                         download_root=str(Path(__file__).resolve().parent / "models"),
                         local_files_only=True)
    probs = dict(model.detect_language(audio, vad_filter=True)[2])
    language = max(LANGUAGES, key=lambda code: probs.get(code, 0))
    segments, _ = model.transcribe(audio, language=language, vad_filter=True, beam_size=5)
    return "".join(s.text for s in segments).strip()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: transcribe.py FILE")
    sys.stdout.buffer.write(transcribe(sys.argv[1]).encode("utf-8"))
