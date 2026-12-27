# One-shot contact permission and recovery

**Research candidate only, synthetic/offline.** Real telephone initiation, warm transfer and live carrier media are disabled in this build. This is an application authorization protocol, not a verified human identity system, legal opinion, consent classifier, or production carrier integration.

## Why an affirmative permission gate?

Missing a withdrawal must not silently authorize another call. The previously evaluated independent packet found only 4/15 permanent opt-outs, 5 additional review holds, six contacts still redialable and two controls wrongly held. That raw grammar is unchanged. A durable *separate* contact permission gate no longer treats lack of a DNC hit as permission. The synthetic Media Streams endpoint remains a loopback-only protocol simulator; it is not an outbound provider and cannot prove authorisation. All synthetic call media require offline STT/LLM/TTS configuration as well as offline telephony; external provider implementations are separate diagnostic code, not an enabled contact path. Synthetic contact/worker flows suppress external Slack alerts and refuse non-offline summary jobs even if credentials are configured. Do not proxy its local media/webhook endpoints from a public origin; the loopback peer check supplements network isolation rather than proving the origin of a misconfigured reverse proxy.

Each contact is scoped to a single deployment database, normalized E.164 destination, exact active agent, channel `voice`, purpose `loan_followup`, and one attempted offline dial. All live telephone paths fail closed even with valid credentials or receipt. There is no operator override, application receipt minting endpoint, automatic reconsent, or ordinary admin DNC removal.

## Trust boundary

An **independently operated external verifier** must attest that identity/phone ownership, affirmative scoped contact permission, and any previous contact review have actually been verified. A named authenticated JWT admin separately approves that assertion through the API. Operators (including named service principals) may consume only an approved grant. The app does not implement that external identity/consent verification process; the local test signer is generated only inside tests. Do not configure the shared verifier key to represent a real verifier until independently reviewed.

The verifier uses HS256 with a separate high-entropy `CONTACT_VERIFIER_KEY` (at least 32 bytes, no default; must not be the app signing, API, or provider key). The service pins algorithm, issuer and audience and rejects invalid, expired, future, extra, incorrectly scoped or replayed claims. This is symmetric trust: the deployment and verifier both hold the key, not a public-key nonrepudiation mechanism. Protect that key separately, rotate and quiesce all workers together, and do not expose it to ordinary operators, logs, frontend or source. The database retains a receipt digest and verifier-key fingerprint, not the original token. An opaque external evidence reference is not itself proof; valid signed assertion authenticity depends on how the external verifier actually operated. No genuine external identity verification was performed in this evaluation.

The permission receipt has exact claims:

| Claim | Required meaning |
|---|---|
| `iss`, `aud` | `voice-contact-verifier`, `voice-contact-permission` |
| `deployment` | exact `DEPLOYMENT_TENANT_ID` |
| `phone` | canonical E.164 destination; only synthetic test targets in this candidate |
| `agent_id` | canonical UUID, matching active deployment agent (default agent `00000000-0000-0000-0000-000000000001`) |
| `channel`, `purpose` | exactly `voice`, `loan_followup` |
| `affirmative` | literal JSON true, not a truthy string/number |
| `evidence_ref`, `jti` | opaque external case reference, unique canonical receipt UUID |
| `iat`, `exp` | integer epoch seconds, issued no later than now, strictly unexpired, maximum 24h |
| `review_of` | exact current contact marker, or null if no marker exists |

After any recorded attempt or signed media contact, the external verifier must issue a fresh affirmative assertion **after** the marker timestamp, explicitly binding that marker. A callback booking, silence, an LLM output, prior grant, manual review release, or the CSV import of contacts cannot provide that assertion. At present only the fixed purpose is supported; another purpose is not an implicit extension. Use synchronized server clocks.

## Server-side state transitions

| Operation | Who | Effect |
|---|---|---|
| `POST /api/v1/contact-permissions/status` `{phone_number}` | admin | Masked last four digits, current `last_contact_ref`, epoch `last_contact_at`, active session / call SID, pending review, permanent DNC. POST keeps raw number out of URL logs. No grant. |
| `POST /api/v1/contact-permissions` `{receipt}` | named JWT admin | Validate separate verifier authenticity, deployment/target/agent/channel/purpose, expiry, fresh marker, no holds/DNC/active session; persist one grant and audit actor. Returns `permission_id`, masked last four, agent, expiry and review marker. |
| `POST /api/v1/calls/initiate` `{phone_number,permission_id,agent_id?,purpose?}` | operator/admin | Check shared admission, DNC/review, hours, offline mode, exact grant scope and current verifier fingerprint. Serialize durable checks and mark consumed plus deterministic synthetic call SID **before** any adapter action. |
| `GET /api/v1/contact-permissions/{id}` | admin | Attributed masked grant audit (issue/approval/consumption/revocation/opaque evidence). No raw receipt, verifier key or full phone. |
| `POST /api/v1/contact-permissions/{id}/revoke` `{evidence_ref}` | named JWT admin | Record revocation actor, time and reference; does not delete history. |
| `POST /api/v1/dnc` | operator/admin | Permanent withdrawal. Own explicit caller opt-out also writes it before any acknowledgement. Legacy DELETE returns 409; ordinary app roles cannot clear DNC. |
| `POST /api/v1/contact-reviews/{id}/release` `{evidence_ref}` | named JWT admin | Clear only that specific review after human examination of separately authorized evidence; syntax-checked case reference is not verified consent. No permission restored or created. |
| Signed local media start/end | signed known-phone local protocol | Durably mark active call and latest contact; clear active only on matching owning call cleanup. A crash leaves active closed-to-contact. Grammar-specific review holds separately update marker and require human review. |
| `POST /api/v1/contact-permissions/reconcile-session` `{receipt}` | named JWT admin | Record a distinct externally verified closure receipt for the exact active call; clears that active marker only, creates a new closure marker and audit row. Never authorizes recontact. |

A closure receipt has issuer `voice-contact-verifier`, **different audience** `voice-contact-session-closure`, canonical phone, deployment, exact active `call_sid`, literal `closure_verified=true`, opaque evidence reference, unique receipt UUID, iat and exp (same strict time bounds). Its external signer must independently verify the session is actually closed, not merely unresponsive. It cannot be used as a permission receipt. After reconciliation a new separately signed affirmative permission must bind the new closure marker. Outstanding DNC and phrase-specific reviews are unaffected.

## Linearization and failure behavior

The SQL contact-state row is upserted/updated inside each permission approval, consumption, revocation, DNC write, review write, signed media transition or reconciliation transaction. This serializes changes for one canonical contact using SQLite write locking or PostgreSQL row locking. A prior-attempt marker invalidates all other grants issued for the previous state, including already approved but unused grants. The grant UUID is replay-protected. If two concurrent operations race, the committed first operation defines the order: revocation committed before consumption blocks it; consumed permission cannot be used twice and any subsequent revocation remains recorded. The deterministic offline call correlation is written before returning the grant to the adapter. A response loss or process failure after consumption **spends** the permission; never automatically retry it. This intentionally does not claim atomicity with an external carrier API.

Permanent DNC, unresolved reviews and active contact block even fresh signed permissions. 409 is a policy denial; 422 is an invalid signed claim or malformed request; 403 is RBAC/deployment denial; 503 is dependency or verifier unavailable or disabled live mode; 429 is shared quota. All are no-dial outcomes. A valid affirmative receipt is a necessary gate, not proof the underlying source claim is true. Readiness separately exposes `contact_permission_ready` and `live_telephony_enabled=false`; general simulator liveness is not dial authorization.

## Migration and rollback / recovery

1. Stop every dial/worker and remove the verifier key on every instance; do not accept traffic during a migration.
2. Quiesce and take an encrypted, access-controlled backup of the full database and quota store. Record the last independently verified consent/DNC evidence; restore into isolated synthetic infrastructure first.
3. Apply `alembic upgrade head` through `0003_contact_permission`. Known precreated schemas may be adopted only if columns, types, primary key, constraints and index match; unknown shapes fail rather than being replaced. No historical contact obtains permission. Nonempty permission, attempt, closure and review history cannot be downgraded by these migrations.
4. If any snapshot is restored, keep the verifier unavailable and rotate to a new independent key **before** allowing synthetic permission tests. A pre-attempt snapshot with its old key could resurrect an already spent receipt; do not treat raw restore as safe. Reconcile every outstanding DNC/review/attempt against external authoritative evidence before issuing new receipts; key rotation invalidates grants signed with the previous fingerprint, not DNC.
5. A crashed active media session stays blocked on reopen. Obtain externally verified session-closure evidence through the dedicated endpoint (ordinary permission or admin assertion not sufficient). Unknown closure stays blocked. Never delete history or reset a volume to recover.
6. Actual production provider, multi-region failover, rollback and identity controls remain unverified; no promotion of this candidate.

Tests: `tests/integration/test_contact_permission.py` (real REST + SQLite including pre/post-attempt restore, races, verifier rotation, scope and role checks), `test_permission_migration.py` (native SQLite Alembic, fresh/exact precreated/unknown shape), `test_shared_admission.py` (two independently launched local app workers + native Valkey/Redis, same SQL database, AOF restart and one-shot race). The signer in `tests/consent_fixture.py` generates only synthetic test evidence and is not a deployed identity service. No raw recordings, human contact records or real provider credentials are involved.
