# Video Cloud Relay MVP (experimental)

This is the first runnable relay prototype for the ChatGPT-to-Windows workflow. It is not a production deployment and must be placed behind HTTPS before any remote use.

## Components
- `app.py`: FastAPI relay with separate user and worker bearer credentials, SQLite job metadata, resumable chunked PPTX upload, worker claims, and private ZIP artifact retrieval.
- `storage.py`: atomic local private-storage adapter for development; keep the storage volume private and persistent.
- `windows_worker.py`: outbound polling worker. It talks to the relay over HTTPS and invokes the already-installed loopback bridge on the Windows machine.
- `Dockerfile`: container definition for the relay API.

## Relay configuration
Copy `.env.example` to a protected environment configuration and generate two different random secrets (at least 32 bytes each):
- `RELAY_USER_TOKEN`: ChatGPT Action/user access.
- `RELAY_WORKER_TOKEN`: Windows worker only.
Never commit real values. Use TLS termination at a trusted reverse proxy/load balancer. Do not expose plain HTTP to the public internet.

Run:
```powershell
cd services/video-cloud-relay
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app:app --host 127.0.0.1 --port 8080
```
For container deployment, mount a private persistent volume at `/data`, inject secrets from the hosting platform, and terminate TLS at the platform ingress.

## Windows worker
Install Python 3.10+ on the Windows PC. Keep the existing video engine and loopback bridge installed and running. Configure:
- `RELAY_URL`: HTTPS URL of the deployed relay.
- `RELAY_WORKER_TOKEN`: worker-only credential.
- `VIDEO_LOCAL_BRIDGE_URL`: normally `http://127.0.0.1:8765`.
- `VIDEO_LOCAL_BRIDGE_TOKEN`: token for the local bridge.
- `VIDEO_WORKER_ID`: unique worker label.

Run:
```powershell
python .\windows_worker.py
```
The worker only makes outbound requests. It does not open an inbound port.

## API flow
1. Authenticated user calls POST /v1/jobs with metadata, SHA-256, explicit relay-storage consent, narration, alignment decisions and storyboard.
2. User uploads the PPTX in 8 MiB chunks using PUT /v1/jobs/{id}/upload/chunks/{index}; GET /v1/jobs/{id}/upload/status resumes missing chunks, then POST /v1/jobs/{id}/upload/complete verifies the full SHA-256 and queues the job. The single-request upload endpoint remains available for smaller files.
3. Windows worker POSTs /v1/worker/jobs/claim, downloads the source using its lease, and calls local bridge Prepare and Render.
4. Worker packages generated artifacts into a ZIP and uploads it with SHA-256.
5. User polls GET /v1/jobs/{id}; when COMPLETE, downloads GET /v1/jobs/{id}/artifacts.

## Important limitations
- The current adapter stores objects on a private local persistent volume. It is not yet a managed S3-compatible object store and does not provide signed URLs; deploy behind HTTPS and protect the volume.
- The sample user/worker bearer tokens are static deployment secrets; production should use per-user OAuth and individually enrolled, revocable worker credentials.
- No rate limiting, admin UI, automated cleanup, worker heartbeat loop, robust retry policy, malware scanning, or production observability is included yet.
- The worker currently expects Skill-generated narration/alignment/storyboard payloads and a running compatible local bridge. It does not invent these assets itself.
- The worker marks uploaded output COMPLETE after bundle upload; QA report contents still require review. Do not equate file transfer with pedagogical quality approval.
- ChatGPT Action must use the real HTTPS relay URL and matching auth. The OpenAPI placeholder must be replaced before import.
- Do not send classroom files to hosted storage without explicit consent and appropriate privacy review.
