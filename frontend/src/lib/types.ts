import type {
  AgentCreate,
  AgentUpdate,
  CallbackCreateRequest,
  DNCAddRequest,
  InitiateCallRequest as GeneratedInitiateCallRequest,
  LoginRequest,
  LoginResponse,
  MeResponse,
  SimulatorRunRequest,
  WarmTransferRequest,
} from "./openapi-types";

export type {
  AgentCreate,
  AgentUpdate,
  CallbackCreateRequest,
  DNCAddRequest,
  LoginRequest,
  LoginResponse,
  MeResponse,
  SimulatorRunRequest,
  WarmTransferRequest,
};

// The UI requires an explicit agent and one-shot server-issued permission even if
// an older generated schema is cached locally during an incremental upgrade.
export type InitiateCallRequest = GeneratedInitiateCallRequest & {
  agent_id: string;
  permission_id: string;
};

export interface ContactPermissionApproval {
  permission_id: string;
  phone_last_four: string;
  agent_id: string;
  expires_at: number;
  review_of: string | null;
}

export interface ContactPermissionAudit extends ContactPermissionApproval {
  channel: string;
  purpose: string;
  issuer: string;
  evidence_ref: string;
  issued_at: number;
  approved_at: number;
  approved_by: string;
  consumed_at: number | null;
  consumed_by: string | null;
  call_sid: string | null;
  revoked_at: number | null;
  revoked_by: string | null;
  revoke_ref: string | null;
}

export interface ContactPermissionStatus {
  phone_last_four: string;
  last_contact_ref: string | null;
  last_contact_at: number | null;
  permanent_dnc: boolean;
  pending_review: boolean;
  active_session: boolean;
}

export interface InitiatedCall {
  call_sid: string;
  status: string;
  mode?: string;
}

export type TabId = "dial" | "calls" | "analytics" | "agents" | "system";
export type UserRole = "viewer" | "operator" | "admin";

export interface AuthUser {
  user_id: string;
  username: string;
  role: UserRole;
  tenant_id: string;
  auth_method?: string;
}

export interface AgentProfile {
  id: string;
  tenant_id?: string;
  name: string;
  description?: string | null;
  system_prompt?: string;
  voice_english: string;
  voice_hindi: string;
  language_mode: string;
  phone_number?: string | null;
  escalation_number?: string | null;
  has_api_key?: boolean;
  greeting_en?: string | null;
  greeting_hi?: string | null;
  is_active?: boolean;
}

export interface CallRecord {
  id: string;
  call_sid: string | null;
  phone: string;
  status: string;
  intent?: string | null;
  loan_amount?: string | null;
  callback_time?: string | null;
  transfer_status?: string | null;
  escalated_to?: string | null;
  summary?: string | null;
  summary_verified?: boolean | null;
  follow_up_action?: string | null;
  sentiment_score?: number | null;
  recording_url?: string | null;
  duration_s: number;
  language: string;
  created_at: string | null;
}

export interface CallTurn {
  turn_index: number;
  speaker: "user" | "agent" | string;
  transcript: string;
  language?: string | null;
  intent?: string | null;
  sentiment?: number | null;
  latency_ms?: number | null;
  created_at?: string | null;
}

export interface LatencySample {
  call_sid?: string;
  turn_index?: number;
  stt_ms?: number;
  llm_ms?: number;
  tts_ms?: number;
  playback_ms?: number;
  orchestration_ms?: number;
  total_ms?: number;
}

export interface LatencyStats {
  sample_count: number;
  avg_stt_ms: number;
  avg_llm_ms: number;
  avg_tts_ms: number;
  avg_playback_ms?: number;
  avg_total_ms: number;
  p50_total_ms?: number;
  p95_total_ms: number;
  recent: LatencySample[];
}

export interface DashboardStats {
  total_calls_today: number;
  avg_duration_seconds: number;
  intent_breakdown: Record<string, number>;
  conversion_metrics?: {
    qualified_calls: number;
    conversion_rate_percent: number;
  };
  intent_false_positive_rate_percent?: number;
  recent_calls: CallRecord[];
  active_calls: number;
  latency?: LatencyStats;
  _warning?: string;
}

export interface HealthInfo {
  status: string;
  env?: string;
  tier?: string;
  db_enabled?: boolean;
  db_connected?: boolean;
  db_crm_ready?: boolean;
  groq_configured?: boolean;
  twilio_configured?: boolean;
  llm_provider?: string;
  stt_provider?: string;
  tts_provider?: string;
}

export interface ReadyzInfo {
  status: string;
  checks?: {
    database_ok?: boolean;
    database_crm_ready?: boolean;
    llm_circuit_breaker?: string;
    stt_circuit_breaker?: string;
  };
}

export interface DncEntry {
  id: string;
  phone: string;
  reason?: string | null;
  source?: string | null;
  created_by?: string | null;
  created_at?: string | null;
}

export interface CallbackBooking {
  id: string;
  call_sid?: string | null;
  lead_id?: string | null;
  phone: string;
  slot_iso: string;
  notes?: string | null;
  status: string;
  created_at?: string | null;
}

export interface SimulatorResult {
  total_calls: number;
  completed_calls: number;
  task_completion_rate: number;
  barge_in_count: number;
  p50_barge_in_stop_ms: number;
  p95_barge_in_stop_ms: number;
  avg_stt_ms: number;
  avg_llm_ms: number;
  avg_tts_ms: number;
  avg_playback_ms: number;
  p50_total_ms: number;
  p95_total_ms: number;
  wall_time_seconds: number;
  errors: string[];
}

export const INTENT_COLORS: Record<string, string> = {
  interested: "#34d399",
  high_ticket: "#f59e0b",
  confused: "#fbbf24",
  angry: "#ef4444",
  callback: "#818cf8",
  not_interested: "#a1a1aa",
  neutral: "#6366f1",
  spam_invalid: "#f87171",
};

export function hasRole(user: AuthUser | null, minimum: UserRole): boolean {
  if (!user) return false;
  const rank: Record<UserRole, number> = { viewer: 1, operator: 2, admin: 3 };
  return rank[user.role] >= rank[minimum];
}

export function formatDuration(seconds: number): string {
  const safe = Math.max(0, Math.round(seconds));
  const m = Math.floor(safe / 60);
  const s = safe % 60;
  return m > 0 ? `${m}m ${s}s` : `${s}s`;
}

export function previewE164(raw: string): string | null {
  const s = raw.trim();
  if (!s) return null;
  const digits = s.replace(/\D/g, "");
  if (s.startsWith("+")) {
    if (digits.startsWith("91")) {
      return digits.length === 12 && /^[6-9]/.test(digits.slice(2, 3)) ? `+${digits}` : null;
    }
    if (digits.startsWith("1")) {
      return digits.length === 11 ? `+${digits}` : null;
    }
    return digits.length >= 10 && digits.length <= 15 ? `+${digits}` : null;
  }
  if (digits.length === 10 && /^[6-9]/.test(digits)) return `+91${digits}`;
  if (digits.length === 12 && digits.startsWith("91") && /^[6-9]/.test(digits.slice(2, 3))) {
    return `+${digits}`;
  }
  if (digits.length === 11 && digits.startsWith("0") && /^[6-9]/.test(digits.slice(1, 2))) {
    return `+91${digits.slice(1)}`;
  }
  return null;
}

export function isPermissionId(value: string): boolean {
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
}
