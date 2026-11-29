# CosyVoice hardware decision — 2026-11-29

## Hardware facts from the user's uploaded preflight report
- OS: Windows 11 Home, build 10.0.26200.
- CPU: AMD Ryzen 7 6800H, 8 cores / 16 logical processors.
- Installed RAM: 15.19 GiB.
- Display adapter detected: AMD Radeon integrated graphics.
- NVIDIA `nvidia-smi`: not available; no NVIDIA GPU/VRAM was reported.
- Python currently on PATH: 3.14.10.
- PyTorch: not installed in the current Python environment.
- Free space on D: 275.47 GiB.

## Decision
Do not perform a full CosyVoice3-0.5B installation or download model weights yet.

The hardware inventory does not show a supported NVIDIA CUDA device. The current environment is Python 3.14, while the upstream CosyVoice README documents a separate Python 3.10 Conda environment and CUDA-oriented dependency setup. The report does not establish that this machine can run the model at acceptable speed or memory use.

A CPU-only experiment may be possible, but the available evidence is insufficient to promise practical inference speed or memory stability on a 16 GiB Windows machine. Treat CPU inference as an experiment, not as the production deployment target.

## Safe next-step sequence
1. Keep the current V2.5/V3.1 Skill and Sherpa-ONNX environment unchanged.
2. Do not install packages into the existing Python 3.14 interpreter.
3. Before any model download, run a small isolated-runtime compatibility check in a separate Python 3.10 environment and confirm that the chosen package set has a supported CPU execution path.
4. If that check passes, download only the required model files to the D: model directory and run one short sample. Monitor RAM use, generation time, output sample rate and audio quality.
5. Stop and clean up the isolated test environment if it causes memory pressure, unstable inference or unacceptable generation speed. Do not start full-course batch generation.
6. Keep Sherpa-ONNX as the verified offline fallback. Continue comparing other lightweight local Mandarin TTS options if CosyVoice CPU performance is inadequate.

## Acceptance gates
A local candidate can be promoted only if:
- It runs without CUDA or paid cloud calls.
- It does not modify the existing video Skill Python environment.
- It generates the same controlled narration set (calm explanation, emphasized key point, guided question).
- Human listening confirms clear Mandarin, natural prosody, distinct delivery styles and no harshness/clipping.
- Measured generation time and peak RAM are acceptable for the intended course workflow.

## Source and evidence boundaries
Hardware values above come from the user's uploaded `cosyvoice_hardware_report.json`.
The official CosyVoice repository documents a Python 3.10 Conda environment and the recommended Fun-CosyVoice3-0.5B-2512 model. It does not publish a guaranteed minimum hardware configuration in the cited setup instructions. No claim is made here that CPU inference is impossible; it is simply unverified on this machine.

Upstream:
- https://github.com/QwenAudio/CosyVoice
- https://huggingface.co/FunAudioLLM/Fun-CosyVoice3-0.5B-2512

## Current status
- Hardware preflight: completed.
- Full model download: not started.
- CosyVoice inference: not tested.
- Production suitability: not established.
- Paid cloud usage: disabled / not authorized.
