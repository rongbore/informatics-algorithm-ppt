# Windows Worker Installer (experimental)

These scripts install the outbound relay worker as a per-user Windows Task Scheduler task. They do not install the video engine or local bridge; those must already be installed, configured and running on the same PC.

## Requirements

- Windows 10/11 with Windows PowerShell 5.1 or PowerShell 7.
- Python 3.10+ available through the Python Launcher (`py.exe`).
- A deployed relay reachable through HTTPS.
- A running local video-engine bridge, normally on `127.0.0.1:8765`.
- A worker-only relay token and a separate local bridge token, each at least 32 characters.

## Install

Run PowerShell in the `services/video-cloud-relay/windows` directory:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\install-worker.ps1
```

On the first run the installer copies `worker.env.example` to `services/video-cloud-relay/worker.env` and exits. Edit that file with the actual relay URL, worker token and local bridge token, then run the installer again.

The installer creates an isolated `.venv-worker`, restricts `worker.env` to the current Windows account and SYSTEM, and registers a Task Scheduler task named `InteractiveLessonVideoWorker`. It runs at user sign-in and is configured to restart after an unexpected exit. It does not expose an inbound network port.

Start immediately:

```powershell
Start-ScheduledTask -TaskName "InteractiveLessonVideoWorker"
```

Check status:

```powershell
Get-ScheduledTask -TaskName "InteractiveLessonVideoWorker" | Get-ScheduledTaskInfo
Get-Content ..\logs\worker-transcript.log -Tail 80
```

Uninstall the scheduled task:

```powershell
.\uninstall-worker.ps1
```

Uninstall retains configuration, logs and work files. Remove them separately after confirming they are no longer needed.

## Security and operational notes

- Never commit `worker.env`; it contains credentials. Keep it outside source control.
- Use a dedicated worker token, not the ChatGPT user token.
- Keep the local bridge bound to loopback only.
- The installer creates a per-user logon task, not a Windows service. The worker starts after that user signs in.
- This package does not provision cloud hosting, TLS, object storage, the local rendering engine, or Tencent Cloud credentials.
- The current worker implementation still requires end-to-end Windows validation. Do not use it for sensitive classroom files until the full transfer and deletion lifecycle has been reviewed.

## Local bridge readiness gate

Before requesting work from the cloud relay, the worker calls the authenticated local `GET /health` endpoint using the local bridge token. It only claims jobs when the response reports `status: ok`, `runner_exists: true`, and `bind: 127.0.0.1`. If the bridge is stopped, the runner is missing, authentication fails, or the reported bind is unexpected, the worker logs the reason, waits, and retries without claiming a job.

For safety, `VIDEO_LOCAL_BRIDGE_URL` must use an explicit loopback host (`127.0.0.1`, `localhost`, or `::1`). Do not point it at a LAN address or public host: the local bridge token is sent to that endpoint. Start the local bridge and confirm its authenticated health endpoint before expecting the Worker to process tasks.
