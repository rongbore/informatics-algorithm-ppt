"""Gentle offline audio mastering for clearer classroom narration.

This stage adjusts tonal balance, dynamics and playback loudness. It does NOT
change the TTS model's prosody, pitch contour, emotion or pronunciation.
"""
from __future__ import annotations
import subprocess
from pathlib import Path

PROFILES = {
    # Mild presence lift and compression; avoids harsh treble or aggressive gain.
    "coach_clear": (
        "highpass=f=75,"
        "equalizer=f=2200:t=q:w=1.0:g=1.3,"
        "equalizer=f=4300:t=q:w=1.2:g=0.6,"
        "acompressor=threshold=0.125:ratio=2.0:attack=15:release=140:makeup=1.15,"
        "alimiter=limit=0.89,"
        "loudnorm=I=-16:TP=-1.5:LRA=8"
    ),
    "coach_warm": (
        "highpass=f=65,"
        "equalizer=f=1800:t=q:w=1.1:g=0.8,"
        "acompressor=threshold=0.14:ratio=1.7:attack=18:release=160:makeup=1.1,"
        "alimiter=limit=0.89,"
        "loudnorm=I=-16:TP=-1.5:LRA=9"
    ),
    "neutral": "loudnorm=I=-16:TP=-1.5:LRA=11",
}

def get_filter(profile: str = "coach_clear") -> str:
    try:
        return PROFILES[profile]
    except KeyError as exc:
        raise ValueError(f"Unknown audio mastering profile: {profile}") from exc

def master_wav(ffmpeg: str, source: str | Path, destination: str | Path,
               profile: str = "coach_clear") -> dict:
    src, dst = Path(source), Path(destination)
    if not src.is_file():
        raise FileNotFoundError(f"Input narration WAV not found: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    command = [
        ffmpeg, "-y", "-i", str(src), "-af", get_filter(profile),
        "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le", str(dst)
    ]
    result = subprocess.run(command, capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
    if result.returncode != 0 or not dst.is_file() or dst.stat().st_size < 1024:
        raise RuntimeError("Audio mastering failed: " + result.stderr[-2000:])
    return {
        "profile": profile,
        "filter": get_filter(profile),
        "output": str(dst),
        "processing": ["high_pass", "presence_eq", "gentle_compression",
                       "peak_limiting", "loudness_normalization"]
            if profile != "neutral" else ["loudness_normalization"],
        "prosody_changed": False,
        "manual_listening_review_required": True,
    }
