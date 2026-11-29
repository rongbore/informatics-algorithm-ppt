# Windows Local Video Bridge (experimental)

## Purpose
This is an experimental, loopback-only adapter for the existing V2.6 runner. It is not yet a remotely reachable ChatGPT connector and does not install itself on the user's PC.

## Requirements
- Windows PowerShell 5.1 or later
- Python 3.10+
- Existing V2.4 engine dependencies, PowerPoint, FFmpeg and FFprobe
- Existing V2.6 runner at scripts/run_video_builder_v2_6.ps1

## First run
Open PowerShell in the engine root:

    $env:VIDEO_ENGINE_ROOT = (Get-Location).Path
    $env:VIDEO_BRIDGE_TOKEN = [Convert]::ToBase64String((1..48 | ForEach-Object { Get-Random -Maximum 256 }))
    python .\bridge\video_bridge_server.py

The service binds only to 127.0.0.1:8765. Keep the token private. Stop with Ctrl+C. Do not expose this port to the internet or LAN.

## API
- GET /health
- POST /v1/uploads?filename=lesson.pptx (raw PPTX bytes)
- POST /v1/jobs/prepare
- GET /v1/jobs/{job_id}
- POST /v1/jobs/render
- GET /v1/jobs

All endpoints require Authorization: Bearer <token>. Uploads are limited to 500 MiB. Only .pptx filenames and Tencent/local TTS selections are accepted. The renderer is invoked with fixed PowerShell parameters; this service does not expose arbitrary shell execution.

## Current limitations / important
- The bridge is an experimental development scaffold, not production-ready.
- The current implementation needs a security and end-to-end test pass before use with real classroom files.
- A plain ChatGPT cloud session cannot call a 127.0.0.1 endpoint. Remote access requires a separately deployed HTTPS gateway or supported connector with authentication, TLS, access control, request-size limits and explicit user consent. Do not use an unauthenticated tunnel.
- The Prepare stage requires the Skill to supply narration JSON. The Render stage requires source-grounded, independently verified alignment decisions and storyboard JSON.
- Do not put Tencent keys in the request. Keep them in the local environment and ensure the V3.1 free-quota guards and postpaid-disabled console setting are active.
- Never report an MP4 as complete until the runner's manifest and media QA confirm it.

## SQLite job recovery (experimental)
Job metadata is now persisted in `bridge_jobs.sqlite3` under the bridge workspace by default. Override with `VIDEO_BRIDGE_DB`. On startup, jobs previously marked QUEUED or IN_PROGRESS are changed to INTERRUPTED; the bridge does not blindly resume PowerShell work. Inspect the job output before manually retrying. Source PPTX and output folders must remain in place for recovered jobs to be useful.

SQLite stores local filesystem paths and job metadata. Protect the workspace with Windows account permissions and do not sync the database to a public/shared location. This does not yet provide distributed locking, multi-instance coordination, automatic cleanup, or guaranteed recovery of an interrupted render.

## Idempotent phase requests and safe recovery

The Worker sends a stable idempotency key for each relay job phase: `<relay-job-id>:prepare` and `<relay-job-id>:render`. The bridge persists the key and a SHA-256 fingerprint of the phase inputs with its SQLite job record. Repeating the same request returns the existing job rather than starting a second PowerShell runner. Reusing a key with different inputs is rejected.

After a bridge restart, jobs that were still `QUEUED` or `IN_PROGRESS` are restored as `INTERRUPTED`. A retry with the same key returns that interrupted record; it does not silently rerun a phase whose output may be incomplete. Inspect the local job workspace and logs before deciding whether to start a fresh, explicitly authorized job. Completed Prepare/Render records remain available and can be returned to a retried Worker.

This is at-most-once runner creation per phase key, not automatic resumption of a PowerShell process. The Worker fails safely on an interrupted phase rather than duplicating potentially expensive rendering.

## Disk-streamed, idempotent PPTX uploads

The local upload endpoint reads the declared request body in bounded 1 MiB blocks, writes it to a staging file, incrementally computes SHA-256, and validates the PPTX ZIP package from disk before moving it into the upload workspace. It does not buffer the complete deck in memory.

The Worker supplies the stable upload key `<relay-job-id>:source`. The bridge records the key, file digest, filename, size and upload ID in SQLite. Repeating an identical upload reuses the original upload ID; reusing the key for different file bytes or metadata is rejected. Legacy clients that omit the key continue to receive a new upload each time.
