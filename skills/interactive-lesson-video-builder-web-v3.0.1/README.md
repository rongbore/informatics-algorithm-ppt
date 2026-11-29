# Interactive Lesson Video Builder — Web Skill V3.0.1

This package is the ChatGPT instruction layer for the existing V2.4 deterministic media engine and V2.6 single-upload orchestration.

## Install
1. Open ChatGPT and navigate to Plugins → Plugin Directory → Skills (labels and availability vary).
2. Choose Add → Upload from your computer.
3. Upload the ZIP package and wait for security scanning.
4. Review warnings before enabling.
5. Upload a PPTX and invoke @interactive-lesson-video-builder.

Skill upload is account/workspace dependent.

## Execution boundary
A plain web Skill cannot access the user's D:\Codex folder, execute PowerShell/Python, use local Sherpa-ONNX model files or run local FFmpeg. Actual MP4 generation requires a separately implemented and authorized local renderer connector. Until then, use planning-only or local handoff mode.

## TTS policy
V3.1 is authoritative: Tencent general TextToVoice only when explicit free-tier guards, verified remaining quota, postpaid-disabled console setting and persistent character ledger all pass; otherwise local offline Sherpa-ONNX. No unauthorized paid calls and no silent Azure/Edge fallback.
