# CosyVoice runtime probe V3.3

## Why a second probe is needed
The first hardware report found 15.19 GiB RAM, Ryzen 7 6800H, AMD integrated graphics, no NVIDIA GPU, Python 3.14.10 and no PyTorch. It did not determine whether a Python 3.10 installation, Conda, WSL2, or an existing Linux distribution is available.

## Official setup facts checked on 2026-11-29
The official QwenAudio/CosyVoice README creates a Conda environment with Python 3.10. Its requirements pin PyTorch 2.3.1 and select CPU ONNX Runtime on Windows, while GPU ONNX Runtime, DeepSpeed and TensorRT are Linux-specific dependencies. The official README does not provide a supported native Windows end-to-end installation guide. The repository's front end selects CUDA when PyTorch reports CUDA available and otherwise selects CPU for its ONNX Runtime sessions. CPU-only execution is therefore technically represented in parts of the code, but full end-to-end compatibility and performance on this user's machine remain unverified.

Sources:
- https://github.com/QwenAudio/CosyVoice
- https://github.com/QwenAudio/CosyVoice/blob/main/requirements.txt
- https://github.com/QwenAudio/CosyVoice/blob/main/cosyvoice/cli/frontend.py

## User machine facts
- Ryzen 7 6800H, 8 cores / 16 threads.
- 15.19 GiB system RAM.
- AMD integrated Radeon graphics; no NVIDIA GPU detected.
- Python 3.14.10 on PATH; no PyTorch installed in that interpreter.
- D: free space 275.47 GiB.

## Current decision
Do not install the complete CosyVoice requirements into the existing Python 3.14 environment. Do not download model weights yet. First inspect whether Python 3.10, Conda, WSL and a Linux distribution are already available. The new PowerShell probe is read-only and creates only a JSON report.

Run from the Skill root:
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\check_cosyvoice_runtime_v33.ps1 -OutputPath .\cosyvoice_runtime_report.json
```

## Decision tree
1. If WSL and an existing Linux distribution are present, inspect that environment before any changes. Do not install or upgrade WSL automatically.
2. If Conda and Python 3.10 are already present, use a separate environment only after reviewing exact dependency compatibility.
3. If neither is present, stop and ask before installing a runtime manager or enabling WSL. These are system-level changes and may require administrator/parent approval.
4. If no supported accelerator is available, only consider a small CPU smoke test after dependency compatibility is confirmed. Do not promise production-speed inference.
5. Keep Sherpa-ONNX intact as the current offline fallback. Never modify the existing Skill Python 3.14 environment.

## Cost and privacy
- Probe makes no network requests.
- Probe installs no packages and downloads no models.
- No cloud TTS calls or paid services.
- Do not upload private voice recordings or clone anyone's voice without explicit permission.

## Acceptance
Before production consideration, generate the same three scripts (calm explanation, emphasized key point, guided question), record peak RAM and real-time factor, preserve native sample rate, and obtain human listening approval. A model is not accepted solely because it generates a WAV file.
