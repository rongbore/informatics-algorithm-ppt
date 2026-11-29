# CosyVoice V3.3 local-engine evaluation plan

## Decision
Evaluate Fun-CosyVoice3-0.5B-2512 as the first expressive Mandarin local TTS candidate. Keep Sherpa-ONNX as the lightweight offline fallback. Do not replace the current provider until the same narration has been generated and listened to on the user's machine.

## Why this candidate
The upstream model card describes Chinese support, pronunciation inpainting, text normalization, and instruction controls for emotion, speed and volume. It lists the model under Apache-2.0. The upstream evaluation table lists the model as 0.5B parameters. These are upstream claims, not a guarantee that a particular Windows PC can run it or that it will meet the classroom voice target.

Upstream sources:
- Repository: https://github.com/QwenAudio/CosyVoice
- Model card: https://huggingface.co/FunAudioLLM/Fun-CosyVoice3-0.5B-2512

## Compatibility warning
The upstream repository's installation instructions create a Python 3.10 environment. It does not provide an official native-Windows installation path in its README; its primary documented setup is Conda/Linux-oriented. Do not install CosyVoice dependencies into the existing Python 3.14 environment used by the video Skill. Do not overwrite the installed Sherpa environment.

Recommended deployment shape:
1. Keep the video Skill and its current Python 3.14 environment unchanged.
2. First run `scripts/preflight_cosyvoice_windows.ps1` and inspect the hardware report.
3. If suitable NVIDIA CUDA hardware is available, evaluate an isolated CosyVoice runtime (preferably WSL2/Linux using a separate Python 3.10 Conda environment).
4. If there is no compatible GPU or the machine cannot support the model, do not force a heavyweight local install. Keep Sherpa local fallback and assess a smaller/CPU-compatible candidate separately.
5. Expose the isolated runtime to the Skill through a local-only adapter/service contract. Never mix its dependencies into the main Skill environment.

## Hardware preflight
Run from the Skill root:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\preflight_cosyvoice_windows.ps1 -OutputPath .\cosyvoice_hardware_report.json
```

The script only inventories Windows, RAM, CPU, display adapters, NVIDIA driver/VRAM via nvidia-smi (if available), Python installations, current PyTorch CUDA visibility (if PyTorch is installed), and free space on the model target drive. It does not install packages, download model files, access cloud APIs, or change system settings.

Review the JSON report before choosing a runtime. Windows display-adapter memory reported by WMI may be approximate; prefer nvidia-smi for NVIDIA VRAM.

## Controlled sample comparison
Use exactly the same three scripts for every candidate:
1. Calm explanation: "同学们，今天我们学习并查集。并查集是一种维护不相交集合的数据结构。"
2. Emphasis: "注意！路径压缩是并查集优化的核心。查找代表元时，要让沿途节点尽可能直接连接到根节点。"
3. Question: "如果两个元素的根节点相同，说明什么？它们已经属于同一个集合。"

Generate at least two takes per delivery style. Preserve native sample rate. Match integrated loudness before listening comparisons; do not infer better quality merely from a louder sample.

## Human acceptance rubric
Score each 1-5:
- Mandarin consonant/vowel clarity and algorithm-term pronunciation
- Natural intonation and pitch variation
- Calm explanation vs emphasis vs question distinction
- Full, present voice without harshness or clipping
- Pause placement and intelligibility at classroom playback volume

Minimum acceptance: average >=4, no category below 3, and human reviewer confirms it is suitable. Machine QA cannot certify expressiveness.

## Cost, privacy and consent
- Local inference only; no paid API or cloud inference is part of this evaluation.
- Do not upload private voice recordings or use voice cloning without explicit rights and consent.
- Model weights are not committed to this repository.
- Check the model and code licenses before redistribution or commercial use.
- No model download or dependency installation is triggered by the preflight script.

## Current status
- Preflight script added.
- Actual hardware compatibility unknown until the report is run.
- CosyVoice model not downloaded or installed.
- No real CosyVoice sample has been generated.
- Sherpa-ONNX remains the only locally verified provider; its first sample did not meet the requested expressive classroom standard.
