# Verification and deployment boundary

This candidate is not a production promotion. The protocol tests use a real local HTTP/WebSocket path and local databases, not a carrier; the speech experiment uses a real pinned recognizer on manufactured audio, not people. Neither result substitutes for the other.

## Operating controls

* **One organization per deployment.** Production requires authentication and a shared admission store. Use exclusive database, Redis namespace, signing keys and deployment credentials for each organization. `DEPLOYMENT_TENANT_ID` rejects foreign principals, even admins; it does **not** add row-level access control to a shared call-history database. Never point different organizations at the same database.
* **Before dialing.** An atomic Redis/Valkey script reserves both per-principal and global capacity from the store clock. A full bucket returns 429 with retry guidance; failure to verify admission returns 503, without calling the provider. The loopback integration test starts two independent application processes, races requests, starts a third worker, inspects store state, pauses and resumes the store. It uses offline dials and does not demonstrate carrier capacity or multi-region failover.
* **Call identity.** A signed TwiML webhook binds the outbound destination and CallSid to a short-lived stream credential carried in the start frame, never in the URL. Don't log TwiML parameters. The signed destination, not arbitrary stream metadata, determines where a verified opt-out is stored. Silence and short backchannels should not cancel playback; sustained voiced frames can interrupt it. Locally observed server clear timing is not handset playout latency.
* **Consent and recording.** Explicit first-party opt-outs go directly to the durable registry before confirmation. The recognizer is a bounded English/Hindi/Hinglish grammar, **not** a regulatory compliance guarantee. A possible broad withdrawal not recognized as permanent is routed to a separate human-review hold when identified. A temporary no-call request or removal from a different channel must not silently become a permanent call ban. Unsupported expressions can be missed. A noncommitted change must never be represented as a saved opt-out. Recording is disabled on all new programmatic dials; the API rejects unknown recording flags. There is no validated mechanism for recording consent. Existing transcripts or legacy recording links still require organization-specific access, retention, and erasure policies.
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

Run migrations before the app against a dedicated database. Migrate from `0001_initial_schema` to `0002_contact_review` before code rollout; stop workers before a downgrade. Downgrade refuses to silently discard any previously saved review decisions, even resolved ones.

On the independently authored local WebSocket packets, the early integrated build yielded 2 of 6 permanent DNC acknowledgments on the original packet. On a separate 18-case packet the early build saved none of 9 explicit withdrawals and falsely saved two controls. Removing interruption markers from caller text and refusing unsupported confirmations reduced false positives: at `f81417f`, only 4 of 15 independently authored positives were persisted, all 15 negative controls remained off DNC, and no unsaved DNC was acknowledged. **That is not adequate recognition.** Permanent DNC, review holds, and spoken acknowledgments are different outcomes and must be counted separately. The independent interruption test passed all 6 scenarios after debounce vs 4/6 before, on local wall-paced audio, not carrier playout. An adverse or held result should never be relabeled a successful permanent opt-out.


**Independent final review-hold trial (`a0a238a`, same previously run packets):** 30/30 phone identities and raw transcripts bound correctly. Of 15 explicit withdrawals, 4 became permanent DNC and a different 5 were put on review; **9/15 actually blocked a subsequent dial, and 6/15 could still be redialed**. Of 15 controls, none became permanent DNC, but **two were incorrectly held**. Zero unsupported opt-out acknowledgments. The separate wall-paced interruption packet was 6/6. These are measured local results, not production consent assurance or a new blind validation. The newer metadata-only attribution adds an originating call SID and turn index, not new detection efficacy. The reference entered by an admin is syntax-checked only: a human must inspect lawful source evidence and who authorized recontact; masked queue data alone cannot adjudicate consent. Do not enable unattended dialing on this evidence.

The CI smoke runner was updated for authenticated start parameters and interruption metadata. A fresh synthetic development run (four variants, 10 conversations each) reported zero transport errors; the upgraded variant achieved 7/10 task completions and 9/10 scripted DNC checks. The latter dominated by negatives is not a claim of 90% opt-out recall; the independent count above is the relevant evidence.
