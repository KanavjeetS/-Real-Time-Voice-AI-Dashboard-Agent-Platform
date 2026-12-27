# Verification and deployment boundary

This candidate is not a production promotion; live telephone initiation, transfer and media are disabled. Protocol tests use a real local HTTP/WebSocket path and local databases, not a carrier. The original synthetic acoustic probe uses manufactured audio; a separate [frozen human read-speech probe](../evals/human_speech/README.md) uses licensed corpus audio. Neither substitutes for human consent, real calls or field validation.

## Operating controls

* **One organization per deployment.** Production requires authentication and a shared admission store. Use exclusive database, Redis namespace, signing keys and deployment credentials for each organization. `DEPLOYMENT_TENANT_ID` rejects foreign principals, even admins; it does **not** add row-level access control to a shared call-history database. Never point different organizations at the same database.
* **Before dialing.** An atomic Redis/Valkey script reserves both per-principal and global capacity from the store clock. A full bucket returns 429 with retry guidance; failure to verify admission returns 503, without calling the provider. The loopback integration test starts two independent application processes, races requests, starts a third worker, inspects store state, pauses/resumes and actually stops/restarts the native Valkey process with local AOF persistence. It uses offline dials and does not demonstrate carrier capacity or multi-region failover.
* **Call identity.** A signed TwiML webhook binds the outbound destination and CallSid to a short-lived stream credential carried in the start frame, never in the URL. Don't log TwiML parameters. The signed destination, not arbitrary stream metadata, determines where a verified opt-out is stored. Silence and short backchannels should not cancel playback; sustained voiced frames can interrupt it. Locally observed server clear timing is not handset playout latency.
* **Consent and recording.** Explicit first-party opt-outs go directly to the durable registry before confirmation. The recognizer is a bounded English/Hindi/Hinglish grammar, **not** a regulatory compliance guarantee. A possible broad withdrawal not recognized as permanent is routed to a separate human-review hold when identified. A temporary no-call request or removal from a different channel must not silently become a permanent call ban. Unsupported expressions can be missed. A noncommitted change must never be represented as a saved opt-out. Live dialing, transfer, and media are disabled altogether; the API rejects unknown recording flags. There is no validated mechanism for recording consent. Existing transcripts or legacy recording links still require organization-specific access, retention, and erasure policies.
* **Language.** A configured English/Hindi agent supplies its language before streaming or buffered recognition starts. Auto mode leaves the first buffered hint unspecified; a streaming provider's default is not validation of automatic language switching. The acoustic result below explicitly supplies a language code.

## Synthetic acoustic diagnostic

[Fixed packet](../evals/acoustic_probe/packet.json) · [raw and scored observations](../evals/acoustic_probe/results/). Twelve original sentences: six English with three synthesized voice settings, six Hindi with one setting. G.711/8 kHz; 24 substantive clips and two non-speech controls. These settings are not independent human speakers. A single multilingual tiny CTranslate2 recognizer, CPU int8, with fixed weights (see raw receipts), VAD/beam/language and clip hashes unchanged between arms. Gold labels were not fed to inference; the revised arm reuses a **development-known** packet. WER includes insertions and can exceed 100%.

| Arm | Exact /24 | Word errors /176 | Empty substantive clips | Non-speech controls empty |
|---|---:|---:|---:|---:|
| Baseline (input clock omitted) | 0 | 402 (228.4%) | 2 | 2/2 |
| Rejected intermediate WAV adapter | 0 | 176 (100.0%) | 24 | 2/2 |
| Explicit 16 kHz band-limited float input | 4 | 119 (67.6%) | 0 | 2/2 |

The failed intermediate arm is retained: the installed AV/faster-whisper combination rejected the decoder's `metadata_errors` option on every clip. Silence in that arm is **not** a successful recognition. The final arm is substantially better on this packet but still poor: English 62/132 errors (47.0%); Hindi 57/44 (129.5%, 0/6 exact). **Do not deploy for unattended multilingual consent.** The FSK simulator is protocol tooling, not genuine speech recognition. No human, carrier, or customer calls or credentials were used.

### Reproduction (offline, Linux)

Provide the locally installed package versions and pinned Systran/faster-whisper-tiny revision listed in the observation receipts. Do not download dependencies or weights as part of evaluation. Use isolated output directories; evidence files are exclusive creation. The example assumes a local environment with eSpeak NG, PyAV and numpy, and (for inference) the pinned recognizer.

```sh
export PYTHONPATH="$PWD/backend:$PWD"
python evals/acoustic_probe/probe.py render /tmp/voice-diagnostic-fixtures
unshare -Urn -- python evals/acoustic_probe/probe.py infer /tmp/voice-diagnostic-fixtures /path/to/verified/local/model /tmp/voice-observations.json
python evals/acoustic_probe/probe.py score /tmp/voice-diagnostic-fixtures /tmp/voice-observations.json /tmp/voice-metrics.json
```

Compare `blind.json`, label hashes and waveform hashes first; a different renderer or version is a different experiment. If unprivileged network namespaces are unavailable, use a prebuilt local Linux container with `--network=none`; do not run network-capable inference. A route-isolated namespace and explicit ONNX Runtime telemetry disablement were used for the recorded runs. Weights, recordings and credentials are not distributed.

### Remaining acceptance gates

Independent, appropriately consented human speech across accents and realistic overlap; real carrier delivery and playout; consistent opt-out recognition including ambiguous or contradictory language; database migration/restart and recovery in a genuine non-production hosting environment. Do not infer these from synthetic transcripts, native-store tests or model benchmarks.


## Review workflow and independent checks

A pending review blocks new dials to its signed number across worker restarts. No raw speech or transcript is copied into the review table. An admin may list the open cases (signed call SID, turn index and masked destination) at `GET /api/v1/contact-reviews`, consult the separately authorized case, and release one specific review at `POST /api/v1/contact-reviews/{id}/release` with a nonempty external case reference. The service records reviewer identity and timestamp; it does **not** certify the external evidence. Releasing a review cannot release other reviews or remove permanent DNC. There is no automatic expiration or redial; retention and manual reconciliation remain operator responsibilities. A failed review write is never acknowledged as saved. Don't resume live dialing after a database outage until unresolved requests are reconciled.

Run migrations before the app against a dedicated database. Migrate to `0003_contact_permission` (via 0002) before any new staging code rollout; stop workers before migration or restore. Downgrade refuses to silently discard saved consent, attempt, closure or review decisions, even resolved ones. See [restore and reconciliation protocol](contact-permissions.md).

On the independently authored local WebSocket packets, the early integrated build yielded 2 of 6 permanent DNC acknowledgments on the original packet. On a separate 18-case packet the early build saved none of 9 explicit withdrawals and falsely saved two controls. Removing interruption markers from caller text and refusing unsupported confirmations reduced false positives: at `f81417f`, only 4 of 15 independently authored positives were persisted, all 15 negative controls remained off DNC, and no unsaved DNC was acknowledged. **That is not adequate recognition.** Permanent DNC, review holds, and spoken acknowledgments are different outcomes and must be counted separately. The independent interruption test passed all 6 scenarios after debounce vs 4/6 before, on local wall-paced audio, not carrier playout. An adverse or held result should never be relabeled a successful permanent opt-out.


**Independent final review-hold trial (`a0a238a`, same previously run packets):** 30/30 phone identities and raw transcripts bound correctly. Of 15 explicit withdrawals, 4 became permanent DNC and a different 5 were put on review; **9/15 actually blocked a subsequent dial, and 6/15 could still be redialed**. Of 15 controls, none became permanent DNC, but **two were incorrectly held**. Zero unsupported opt-out acknowledgments. The separate wall-paced interruption packet was 6/6. These are measured local results, not production consent assurance or a new blind validation. The newer metadata-only attribution adds an originating call SID and turn index, not new detection efficacy. The reference entered by an admin is syntax-checked only: a human must inspect lawful source evidence and who authorized recontact; masked queue data alone cannot adjudicate consent. Do not enable unattended dialing on this evidence.

The CI smoke runner was updated for authenticated start parameters and interruption metadata. A fresh synthetic development run (four variants, 10 conversations each) reported zero transport errors; the upgraded variant achieved 7/10 task completions and 9/10 scripted DNC checks. The latter dominated by negatives is not a claim of 90% opt-out recall; the independent count above is the relevant evidence.


## One-shot permission lifecycle hardening (separate from recognition)

The raw DNC grammar was not tuned against either earlier independent packet. The historical permanent DNC recall remains **4/15**; the prior 9/15 no-redial and two false phrase-specific holds are not relabeled as recognition success. A new default-deny contact permission layer separately prevents an offline REST dial without a fresh, externally signed, deployment/phone/agent/voice/loan-followup scoped affirmative receipt approved by a named admin. Its one permitted attempt is durably spent before the adapter, including an ambiguous lost response. Every signed known-phone simulated media session creates a durable after-contact marker and blocks a new permission during an active or unreconciled session. A separate signed session-closure receipt can record externally verified closure but cannot authorize redial; a fresh after-marker affirmative receipt is still required. Permanent DNC cannot be deleted. [Protocol, threats and recovery](contact-permissions.md).

Native local test drill with private Valkey 8.1.4 and shared SQLite: two real application worker processes; 16 same-principal requests with individually approved synthetic scopes yielded 2 admitted and 14 rate-limited; global cap 5, no partial debit, fresh third worker could not reset quota. Native process suspension denied with 503, then AOF stop/restart recovered the same quota state. A separate 4-request race across two workers with two permissions for the same contact admitted exactly one offline stub action; a fresh worker could not reuse the spent/stale permissions. Local backup and reopen preserve DNC, consumed grant, active session and receipt audit. A pre-attempt snapshot requires coordinated verifier removal/rotation; raw same-key restoration is unsafe. These are single-host synthetic recovery demonstrations, not carrier, PostgreSQL deployment, distributed failover, or external identity verification.

Independent sealed runtime lifecycle evaluation at `81447b91d5d76bdb531eac8b845a0542ce658cb7` (tree `ac71332ae9f460e5df4c54b58de55c453ff2cd67`) passed **22/22** independently authored policy cases against actual local REST, SQLite and signed simulated media, including eligible one-shot offline actions, denied cases, key rotation, and recovered active session state. This demonstrates the fail-closed authorization boundary, not improved raw opt-out recognition or real customer/issuer proof. Hidden case content and raw synthetic transcripts remain with the independent reviewer.

The new human corpus diagnostic preserves a material adverse finding: 32 English/Hindi read-speech clips (16/16), tiny auto WER 35.8% EN and 107.0% HI, known-locale 35.8% EN and 108.5% HI, zero exact. Base auto English only 27.0%, 1/16 exact; Hindi and hinted base are incomplete (repeated SIGKILL/137, no certified score; a bounded extra attempt was not started below memory threshold). No provider or default speech model change. This is not natural spontaneous caller language, PSTN, accents, or proof of consent. See [frozen packet and aggregate evidence](../evals/human_speech/README.md).

Live release gates remain: real separately verified identity and affirmative-consent provider integration, lawful data retention and deletion policy, representative spontaneous human consent/withdrawal speech and overlap incl Hindi/Hinglish, carrier delivery/latency/transfer/cancellation, independent deployment recovery on the intended database and live rollback procedures. Until then keep this candidate draft, synthetic-only and not for unattended calls.


### Coverage-instrumentation correction

On immutable runtime candidate `81447b91`, all 323 backend tests passed but the unchanged 86% line-coverage gate failed at **85.66%** under the default Coverage.py tracer. Retained that adverse run. An identical 27-test consent REST integration suite was measured twice: default tracer reported 182/266 lines (68%, including successful audited approval/consume statements falsely uncovered after SQLAlchemy asynchronous greenlet switches); explicit thread + greenlet-aware tracing reported 235/266 (88%). The test results and asserted persisted rows were identical. Configure the Coverage.py run concurrency for the actual SQLAlchemy greenlet/thread execution model, do not lower the 86% threshold, and do not directly compare historical default-tracer coverage percentages to corrected-tracer results. Added genuine rollback, named-scope and unavailable-store assertions (actual SQLite abort triggers prove a failed approval/consumption cannot persist or trigger the offline adapter). The corrected full run passed **327/327 tests**, zero skips/failures/errors, and **88.23%** line coverage against the unchanged 86% requirement. Contact permission code measured 246/266 lines (92%) with corrected instrumentation. The evaluated runtime source itself was unchanged; do not represent the tracer correction as a quality or accuracy uplift.


### Deterministic frontend bundle

The first isolated exact frontend production-bundle attempt failed when the inherited Next.js Google Inter loader could not download seven font resources. Preserve that failed observation; it was neither a speech-provider call nor a successful build. The narrow remedy removes the external font loader, retaining installed Inter if available and an OS system sans-serif fallback with the existing layout, sizing and colors. No font binary or license-dependent asset was added.


After the font correction, the default Turbopack build inside a route-less network namespace hit a local compiler IPC failure; the attempt to enable only namespace loopback was denied by the environment and stopped. The repository's existing `npm run build:webpack` command was then run in an isolated network namespace with only the loopback interface and no external routes; it compiled, typechecked, generated static pages and completed successfully (routes `/` and `/_not-found`, exit 0). This proves a local offline production bundle via the supported Webpack path. Default hosted Turbopack CI remains a separate gate.

The exact post-consent-change loopback protocol smoke (prior to the font-only change) ran four variants × 10 scripted conversations with zero transport errors in each; S0 task completion 7/10 and scripted DNC checks 9/10 (mostly controls, not independent recall). The additional 6-concurrent-call synthetic probe completed 6/6, zero errors, 2.06 calls/s and p95 turn 361ms. The smoke uses no database for scripted scoring and is not a consent-permission, carrier or production load test.
