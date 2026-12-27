/**
 * Auto-generated from ../docs/openapi.json by scripts/sync-openapi.mjs.
 * Do not edit manually; run `npm run sync:api` after backend OpenAPI changes.
 */

export const OPENAPI_METADATA = {
  title: "AI Calling Agent API",
  version: "1.0.0",
  pathCount: 36,
  schemaCount: 19,
} as const;

export const OPENAPI_PATHS = [
  "/api/v1/agents",
  "/api/v1/agents/{agent_id}",
  "/api/v1/analytics/latency",
  "/api/v1/analytics/overview",
  "/api/v1/auth/login",
  "/api/v1/auth/me",
  "/api/v1/callbacks",
  "/api/v1/calls",
  "/api/v1/calls/initiate",
  "/api/v1/calls/recording-status",
  "/api/v1/calls/status",
  "/api/v1/calls/{call_id}/callbacks",
  "/api/v1/calls/{call_id}/transfer",
  "/api/v1/calls/{call_id}/turns",
  "/api/v1/contact-permissions",
  "/api/v1/contact-permissions/reconcile-session",
  "/api/v1/contact-permissions/status",
  "/api/v1/contact-permissions/{permission_id}",
  "/api/v1/contact-permissions/{permission_id}/revoke",
  "/api/v1/contact-reviews",
  "/api/v1/contact-reviews/{review_id}/release",
  "/api/v1/crm/leads",
  "/api/v1/dashboard/stats",
  "/api/v1/debug/llm-test",
  "/api/v1/debug/providers",
  "/api/v1/debug/smoke-test",
  "/api/v1/debug/stt-test",
  "/api/v1/debug/tts-test",
  "/api/v1/dnc",
  "/api/v1/dnc/{phone_number}",
  "/api/v1/recordings/{call_id}",
  "/api/v1/simulator/run",
  "/api/v1/ws/twilio/twiml",
  "/health",
  "/healthz",
  "/readyz",
] as const;

export type OpenApiPath = (typeof OPENAPI_PATHS)[number];

/** Multi-tenant voice agent creation payload. */
export interface AgentCreate {
  "tenant_id"?: string;
  "name": string;
  "description"?: string | null;
  "system_prompt": string;
  "voice_english"?: string;
  "voice_hindi"?: string;
  "language_mode"?: string;
  "phone_number"?: string | null;
  "escalation_number"?: string | null;
  "api_key"?: string | null;
  "greeting_en"?: string | null;
  "greeting_hi"?: string | null;
}

/** Partial update payload for multi-tenant voice agent profiles. */
export interface AgentUpdate {
  "name"?: string | null;
  "description"?: string | null;
  "system_prompt"?: string | null;
  "voice_english"?: string | null;
  "voice_hindi"?: string | null;
  "language_mode"?: string | null;
  "phone_number"?: string | null;
  "escalation_number"?: string | null;
  "api_key"?: string | null;
  "greeting_en"?: string | null;
  "greeting_hi"?: string | null;
  "is_active"?: boolean | null;
}

export interface Body_call_status_callback_api_v1_calls_status_post {
  "CallSid"?: string;
  "CallStatus"?: string;
  "To"?: string;
  "From"?: string;
}

export interface Body_recording_status_callback_api_v1_calls_recording_status_post {
  "CallSid"?: string;
  "RecordingUrl"?: string;
  "RecordingStatus"?: string;
}

export interface Body_twiml_connect_api_v1_ws_twilio_twiml_post {
  "CallSid"?: string;
}

/** Payload for explicitly booking a callback slot for a call/lead. */
export interface CallbackCreateRequest {
  "slot_iso": string;
  "phone_number"?: string;
  "lead_id"?: string | null;
  "notes"?: string;
}

/** Externally verified and signed receipt; no operator-created checkbox consent. */
export interface ContactPermissionApproval {
  "receipt": string;
}

export interface ContactPermissionRevocation {
  "evidence_ref": string;
}

export interface ContactPermissionStatus {
  "phone_number": string;
}

/** Payload to register a phone number on the DNC blocklist. */
export interface DNCAddRequest {
  "phone_number": string;
  "reason"?: string;
}

export interface HTTPValidationError {
  "detail"?: ValidationError[];
}

/** Request body for triggering an outbound voice call. */
export interface InitiateCallRequest {
  "phone_number": string;
  "agent_id"?: string | null;
  "lead_name"?: string | null;
  "permission_id"?: string | null;
  "purpose"?: string;
}

/** Username/password login payload. */
export interface LoginRequest {
  "username": string;
  "password": string;
}

/** Bearer token response with RBAC role metadata. */
export interface LoginResponse {
  "access_token": string;
  "token_type"?: string;
  "expires_in": number;
  "user_id": string;
  "username": string;
  "role": string;
  "tenant_id": string;
}

/** Current authenticated principal profile. */
export interface MeResponse {
  "user_id": string;
  "username": string;
  "role": string;
  "tenant_id": string;
  "auth_method": string;
}

/** Reference to a separately adjudicated case; never paste caller conversations here. */
export interface ReviewRelease {
  "evidence_ref": string;
}

/** Configuration for launching an offline simulator run. */
export interface SimulatorRunRequest {
  "calls"?: number;
  "concurrency"?: number;
  "seed"?: number;
}

export interface ValidationError {
  "loc": Array<string | number>;
  "msg": string;
  "type": string;
  "input"?: Record<string, unknown>;
  "ctx"?: Record<string, unknown>;
}

/** Optional override target number for warm transfer. */
export interface WarmTransferRequest {
  "target_number"?: string | null;
}

