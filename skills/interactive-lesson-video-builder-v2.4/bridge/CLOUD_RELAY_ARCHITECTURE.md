# Cloud Relay Architecture for ChatGPT and Windows Video Engine

Status: design contract; not deployed.

## Decision

Use an outbound-polling Windows worker rather than exposing the user's PC or loopback bridge to the public internet.

1. ChatGPT Action calls a hosted HTTPS API.
2. Hosted relay stores a job and upload reference.
3. Windows worker initiates outbound HTTPS requests to claim work.
4. Worker invokes the existing loopback-only V2.6 runner locally.
5. Worker uploads generated artifacts to private object storage using short-lived scoped grants.
6. ChatGPT retrieves job state and artifacts through authenticated HTTPS endpoints.

The Windows machine never accepts inbound internet connections. The local bridge remains bound to 127.0.0.1.

## Trust boundaries

- ChatGPT Action to Relay: TLS plus per-user API credential/OAuth. Never put long-lived secrets in prompts.
- Windows worker to Relay: separate machine credential, rotatable/revocable and least-privilege.
- Relay to object storage: short-lived signed URLs scoped to one job and object key.
- Worker to local engine: loopback only; no arbitrary shell/API endpoint.
- Files remain private. Explicit user consent is required before relay/object-storage upload.

## Job protocol

States: QUEUED, CLAIMED, RUNNING_PREPARE, PREPARE_COMPLETE, RUNNING_RENDER, QA_PENDING_REVIEW, COMPLETE.
Failure states: FAILED, CANCELLED, INTERRUPTED, EXPIRED.

A lease includes lease_id, lease_expires_at, heartbeat interval and idempotency key. Workers renew only their own lease. Expired leases return to QUEUED only before irreversible work; otherwise mark INTERRUPTED for inspection. Never silently duplicate a render.

## Required controls

- TLS 1.2+ and HSTS.
- OAuth 2.0 or per-user API keys with rotation, revocation and scopes.
- Worker-specific credentials, not shared user tokens.
- Request size limits, content-type validation, PPTX ZIP/package validation and SHA-256.
- Rate limits, concurrency quotas, leases, heartbeats and timeouts.
- Strict per-user/per-job authorization for status and artifact requests.
- Private object storage, short-lived signed URLs, expiry and cleanup.
- Audit events without secrets, auth headers, prompt bodies or file contents.
- No public callback to Windows; no port forwarding or unauthenticated tunnels.
- Secrets stored in Windows Credential Manager or protected service environment; never commit credentials.
- Tencent TTS remains free-quota-first; provider allowlist local and explicitly enabled Tencent; paid fallback disabled.

## ChatGPT integration

The OpenAPI Action describes only the hosted relay API. It requires a real HTTPS domain controlled by the operator and an authentication scheme supported by the target ChatGPT configuration. A placeholder host is not deployable. The Action must not point at localhost.

## Release gates

1. Relay deployed to an operator-controlled HTTPS domain.
2. Worker enrollment, rotation and revocation tested.
3. Cross-user job/artifact access tests pass.
4. Upload/download grants expire and cannot access other objects.
5. End-to-end Windows test produces a real MP4 and retrieves it through the Action.
6. User explicitly approves file transfer to hosted relay.
