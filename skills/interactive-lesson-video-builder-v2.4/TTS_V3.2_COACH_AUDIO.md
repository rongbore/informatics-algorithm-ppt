# V3.2 Coach narration audio treatment

## What V3.2 changes
The V3.2 post-processing stage is applied after slide narration segments are assembled and before MP3 encoding. It provides:
- A gentle 75 Hz high-pass filter to reduce low-frequency rumble.
- A restrained 2.2 kHz / 4.3 kHz presence lift to help consonant intelligibility.
- Gentle compression to reduce excessive loud/quiet variation.
- Peak limiting and EBU-style loudness normalization targeting -16 LUFS / -1.5 dBTP.
- Three selectable profiles: `coach_clear` (default), `coach_warm`, and `neutral`.

Run the audio generator with:
```powershell
python .\scripts\generate_audio_v31.py --input narration.json --output .\output --config .\config\tts_v31.json --provider local --all-slides --profile coach_clear
```

Choose `--profile coach_warm` for a less bright tone or `--profile neutral` for loudness normalization only. These are restrained mastering profiles; do not increase gain or treble aggressively.

## Important limitation: mastering is not acting
The current AISHELL-3 VITS adapter exposes speaker ID, speed and silence scale. It does not expose a reliable natural-language emotion control or direct pitch-contour control. EQ, compression and normalization can improve perceived clarity, consistency and playback level, but cannot turn a flat synthesized delivery into convincing expressive coaching.

For stronger intonation, emphasis and emotional range, the next technical step is a controlled comparison against a more expressive Mandarin TTS model (for example, a locally hosted F5-TTS or CosyVoice-family model), subject to machine capability, model license and offline dependency checks. Do not silently switch providers or enable paid cloud synthesis.

## Listening protocol
Create two short samples from the same narration:
1. Original V3.1 local output.
2. V3.2 `coach_clear` output.

Compare at matched playback loudness. Evaluate consonant clarity, sibilance/harshness, clipping, fatigue, natural pauses and perceived emphasis. Louder is not automatically clearer; reject any version with sharp, piercing high frequencies or audible pumping.

Human listening review remains required. Machine checks do not certify voice naturalness or emotional expressiveness.


## Finding from the first real Windows sample
The supplied `local_tts_v31_smoke.wav` sample is mono PCM at **8,000 Hz**. Its measured peak is approximately **-10.8 dBFS**, integrated RMS is approximately **-28.3 dBFS**, and it has no clipped samples. This is consistent with the user's perception of a quiet, bandwidth-limited voice. The 8 kHz sample rate has a 4 kHz Nyquist limit; therefore an EQ band above 4 kHz cannot improve this source. V3.2 was adjusted to keep its presence EQ below that limit and to preserve the source sample rate instead of upsampling it and implying that extra detail had been restored.

Important: upsampling an 8 kHz recording to 24 kHz does not recreate missing high-frequency speech detail. To materially improve clarity, compare a higher-bandwidth Mandarin TTS model and inspect its native output sample rate before selecting it. Loudness normalization may improve playback level, but it cannot restore lost bandwidth or create natural pitch/emotion variation.
