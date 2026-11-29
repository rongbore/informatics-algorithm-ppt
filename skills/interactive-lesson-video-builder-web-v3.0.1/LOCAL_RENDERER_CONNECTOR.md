# Local Windows renderer connector contract

Status: specification only. This document does not install a connector or create a local connection.

## Required fixed actions
- inspect_pptx(upload_id): slide count, extracted content and warnings.
- prepare_video(upload_id, manifest): job ID, slide previews, phrase audio and measured timing.
- render_video(job_id, storyboard, verified_alignment): render job ID.
- get_job(job_id): state, sanitized logs and verified artifact metadata.
- get_artifact(job_id, artifact_id): retrieve a specific output.
- cancel_job(job_id): cancellation status.

## Security
- Bind to localhost by default; never expose an unauthenticated LAN/internet port.
- Use short-lived authentication and explicit file-transfer consent.
- Restrict files to an allowlisted workspace; reject path traversal and arbitrary absolute paths.
- Never expose generic shell/PowerShell execution. Invoke only fixed, validated V2.6 runner commands.
- Enforce upload size, output size, job timeout and concurrency limits.
- Keep Tencent credentials in local secret storage and redact logs.
- Cloud TTS requires explicit user authorization, verified free quota, postpaid disabled and a persistent character ledger. Never pay or silently fall back to paid providers.
- Return real artifact IDs, SHA-256 values and FFprobe metadata only.

## Acceptance tests
1. Unauthenticated request rejected.
2. Path traversal rejected.
3. Valid PPTX inspection returns exact slide count.
4. Phrase timing is measured, not estimated.
5. Ambiguous visual/speech mapping omits focus overlay.
6. MP4 passes full decode, stream metadata, duration and slide coverage checks.
7. Failed Tencent guard prevents cloud request.
8. Missing local model returns INCOMPLETE without paid fallback.
9. Secrets never appear in responses or logs.
10. Cancellation and temporary-file cleanup work.

A ChatGPT Skill ZIP alone cannot run the local Windows engine.
