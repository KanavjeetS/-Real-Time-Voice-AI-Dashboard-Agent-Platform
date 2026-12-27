import type {
  AgentCreate,
  AgentProfile,
  AgentUpdate,
  CallbackBooking,
  CallbackCreateRequest,
  CallRecord,
  CallTurn,
  ContactPermissionApproval,
  ContactPermissionAudit,
  ContactPermissionStatus,
  DashboardStats,
  DNCAddRequest,
  DncEntry,
  HealthInfo,
  InitiatedCall,
  InitiateCallRequest,
  LatencyStats,
  LoginRequest,
  LoginResponse,
  MeResponse,
  ReadyzInfo,
  SimulatorResult,
  SimulatorRunRequest,
} from "./types";

export const DEFAULT_API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:18081";

export const DEFAULT_WS_BASE_URL =
  process.env.NEXT_PUBLIC_WS_URL || "ws://localhost:18081";

export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;

  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

export function formatApiErrorDetail(detail: unknown): string {
  if (typeof detail === "string" && detail.trim()) {
    return detail.trim();
  }
  if (Array.isArray(detail)) {
    const msgs = detail
      .map((item) => {
        if (typeof item === "object" && item !== null && "msg" in item) {
          return String((item as { msg: unknown }).msg);
        }
        return String(item);
      })
      .filter(Boolean);
    if (msgs.length > 0) return msgs.join("; ");
  }
  return "Request failed.";
}

function parseErrorBody(rawText: string, status: number): { message: string; detail: unknown } {
  if (!rawText || !rawText.trim()) {
    return { message: `HTTP ${status}`, detail: null };
  }
  try {
    const parsed: unknown = JSON.parse(rawText);
    if (typeof parsed === "object" && parsed !== null) {
      const record = parsed as Record<string, unknown>;
      if ("detail" in record) {
        return { message: formatApiErrorDetail(record.detail), detail: record.detail };
      }
      if (typeof record.message === "string" && record.message.trim()) {
        return { message: record.message.trim(), detail: parsed };
      }
      if (typeof record.error === "string" && record.error.trim()) {
        return { message: record.error.trim(), detail: parsed };
      }
    }
    return { message: `HTTP ${status}`, detail: parsed };
  } catch {
    const snippet = rawText.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim().slice(0, 180);
    return { message: snippet || `HTTP ${status}`, detail: rawText };
  }
}

export interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "DELETE";
  body?: unknown;
  timeoutMs?: number;
  signal?: AbortSignal;
  sensitive?: boolean;
}

export interface VoiceApiClientOptions {
  baseUrl?: string;
  defaultTimeoutMs?: number;
  fetchImpl?: typeof fetch;
  onUnauthorized?: () => void;
}

export class VoiceApiClient {
  readonly baseUrl: string;
  private readonly defaultTimeoutMs: number;
  private readonly fetchImpl: typeof fetch;
  private token: string | null = null;
  private onUnauthorized?: () => void;

  constructor(options: VoiceApiClientOptions = {}) {
    this.baseUrl = (options.baseUrl ?? DEFAULT_API_BASE_URL).replace(/\/+$/, "");
    this.defaultTimeoutMs = options.defaultTimeoutMs ?? 15_000;
    this.fetchImpl = options.fetchImpl ?? ((input, init) => fetch(input, init));
    this.onUnauthorized = options.onUnauthorized;
  }

  setToken(token: string | null): void {
    this.token = token ? token.trim() : null;
  }

  getToken(): string | null {
    return this.token;
  }

  setOnUnauthorized(handler: (() => void) | undefined): void {
    this.onUnauthorized = handler;
  }

  resolveRecordingUrl(recordingUrl: string | null | undefined): string | null {
    if (!recordingUrl) return null;
    const trimmed = recordingUrl.trim();
    if (!trimmed) return null;

    if (trimmed.startsWith("/api/v1/recordings/")) {
      return `${this.baseUrl}${trimmed}`;
    }

    try {
      const parsed = new URL(trimmed);
      const baseOrigin = new URL(this.baseUrl).origin;
      if (parsed.origin === baseOrigin && parsed.pathname.startsWith("/api/v1/recordings/")) {
        return `${this.baseUrl}${parsed.pathname}${parsed.search}`;
      }
    } catch {
      return null;
    }

    return null;
  }

  async fetchRecordingBlobUrl(recordingUrl: string, timeoutMs = 15_000): Promise<string> {
    const resolved = this.resolveRecordingUrl(recordingUrl);
    if (!resolved) {
      throw new ApiError(400, "Refused non-proxy recording URL");
    }
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const headers: Record<string, string> = {};
      if (this.token) {
        headers.Authorization = `Bearer ${this.token}`;
      }
      const res = await this.fetchImpl(resolved, {
        method: "GET",
        headers,
        signal: controller.signal,
      });
      if (!res.ok) {
        const text = await res.text();
        const { message, detail } = parseErrorBody(text, res.status);
        throw new ApiError(res.status, message, detail);
      }
      const blob = await res.blob();
      return URL.createObjectURL(blob);
    } finally {
      clearTimeout(timer);
    }
  }

  private async request<T>(path: string, options: RequestOptions = {}): Promise<T> {
    const controller = new AbortController();
    const timeoutMs = options.timeoutMs ?? this.defaultTimeoutMs;
    const timer = setTimeout(() => controller.abort(), timeoutMs);

    const externalSignal = options.signal;
    const onExternalAbort = () => controller.abort();
    if (externalSignal) {
      if (externalSignal.aborted) {
        controller.abort();
      } else {
        externalSignal.addEventListener("abort", onExternalAbort, { once: true });
      }
    }

    const headers: Record<string, string> = {
      Accept: "application/json",
    };
    if (this.token) {
      headers.Authorization = `Bearer ${this.token}`;
    }
    let serializedBody: string | undefined;
    if (options.body !== undefined) {
      headers["Content-Type"] = "application/json";
      serializedBody = JSON.stringify(options.body);
    }

    try {
      const res = await this.fetchImpl(`${this.baseUrl}${path}`, {
        method: options.method ?? "GET",
        headers,
        body: serializedBody,
        signal: controller.signal,
      });

      const rawText = await res.text();
      if (!res.ok) {
        if (res.status === 401 && path !== "/api/v1/auth/login" && this.onUnauthorized) {
          this.onUnauthorized();
        }
        if (options.sensitive) {
          throw new ApiError(res.status, `Request rejected (HTTP ${res.status}).`);
        }
        const { message, detail } = parseErrorBody(rawText, res.status);
        throw new ApiError(res.status, message, detail);
      }

      if (!rawText.trim()) {
        return {} as T;
      }
      try {
        return JSON.parse(rawText) as T;
      } catch {
        throw new ApiError(res.status, "Invalid JSON response from API", options.sensitive ? undefined : rawText);
      }
    } catch (err) {
      if (err instanceof ApiError) {
        throw err;
      }
      if (err instanceof Error && err.name === "AbortError") {
        throw new ApiError(408, `Request timed out after ${timeoutMs}ms`);
      }
      throw new ApiError(
        0,
        options.sensitive ? "Network request failed" : err instanceof Error ? err.message : "Network request failed"
      );
    } finally {
      clearTimeout(timer);
      if (externalSignal) {
        externalSignal.removeEventListener("abort", onExternalAbort);
      }
    }
  }

  getHealth(): Promise<HealthInfo> {
    return this.request<HealthInfo>("/health", { timeoutMs: 8_000 });
  }

  getHealthz(): Promise<{ status: string }> {
    return this.request<{ status: string }>("/healthz", { timeoutMs: 5_000 });
  }

  async getReadyz(): Promise<{ ok: boolean; statusCode: number; payload: ReadyzInfo }> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 8_000);
    try {
      const res = await this.fetchImpl(`${this.baseUrl}/readyz`, {
        method: "GET",
        headers: { Accept: "application/json" },
        signal: controller.signal,
      });
      const text = await res.text();
      let payload: ReadyzInfo = { status: res.ok ? "ready" : "not_ready" };
      try {
        payload = JSON.parse(text) as ReadyzInfo;
      } catch {
        // ignore non-json
      }
      return { ok: res.ok, statusCode: res.status, payload };
    } finally {
      clearTimeout(timer);
    }
  }

  login(payload: LoginRequest): Promise<LoginResponse> {
    return this.request<LoginResponse>("/api/v1/auth/login", {
      method: "POST",
      body: payload,
    });
  }

  getMe(): Promise<MeResponse> {
    return this.request<MeResponse>("/api/v1/auth/me");
  }

  async listAgents(tenantId?: string): Promise<AgentProfile[]> {
    const qs = tenantId ? `?tenant_id=${encodeURIComponent(tenantId)}` : "";
    const data = await this.request<{ agents?: AgentProfile[] }>(`/api/v1/agents${qs}`);
    return data.agents ?? [];
  }

  getAgent(agentId: string): Promise<AgentProfile> {
    return this.request<AgentProfile>(`/api/v1/agents/${encodeURIComponent(agentId)}`);
  }

  createAgent(payload: AgentCreate): Promise<AgentProfile> {
    return this.request<AgentProfile>("/api/v1/agents", {
      method: "POST",
      body: payload,
    });
  }

  updateAgent(agentId: string, payload: AgentUpdate): Promise<AgentProfile> {
    return this.request<AgentProfile>(`/api/v1/agents/${encodeURIComponent(agentId)}`, {
      method: "PATCH",
      body: payload,
    });
  }

  deactivateAgent(agentId: string): Promise<{ id: string; is_active: boolean }> {
    return this.request<{ id: string; is_active: boolean }>(
      `/api/v1/agents/${encodeURIComponent(agentId)}`,
      { method: "DELETE" }
    );
  }

  getDashboardStats(): Promise<DashboardStats> {
    return this.request<DashboardStats>("/api/v1/dashboard/stats");
  }

  listCalls(limit = 50, offset = 0): Promise<{ calls: CallRecord[]; total: number }> {
    return this.request<{ calls: CallRecord[]; total: number }>(
      `/api/v1/calls?limit=${limit}&offset=${offset}`
    );
  }

  initiateCall(payload: InitiateCallRequest): Promise<InitiatedCall> {
    return this.request<InitiatedCall>("/api/v1/calls/initiate", {
      method: "POST", body: payload, sensitive: true,
    });
  }

  approveContactPermission(receipt: string): Promise<ContactPermissionApproval> {
    return this.request<ContactPermissionApproval>("/api/v1/contact-permissions", {
      method: "POST", body: { receipt }, sensitive: true,
    });
  }

  getContactPermissionStatus(phoneNumber: string): Promise<ContactPermissionStatus> {
    return this.request<ContactPermissionStatus>("/api/v1/contact-permissions/status", {
      method: "POST", body: { phone_number: phoneNumber }, sensitive: true,
    });
  }

  getContactPermissionAudit(permissionId: string): Promise<ContactPermissionAudit> {
    return this.request<ContactPermissionAudit>(`/api/v1/contact-permissions/${encodeURIComponent(permissionId)}`, {
      sensitive: true,
    });
  }

  revokeContactPermission(permissionId: string, evidenceRef: string): Promise<{ revoked: boolean }> {
    return this.request<{ revoked: boolean }>(`/api/v1/contact-permissions/${encodeURIComponent(permissionId)}/revoke`, {
      method: "POST", body: { evidence_ref: evidenceRef }, sensitive: true,
    });
  }

  getCallTurns(callId: string): Promise<{ call_id: string; turns: CallTurn[] }> {
    return this.request<{ call_id: string; turns: CallTurn[] }>(
      `/api/v1/calls/${encodeURIComponent(callId)}/turns`
    );
  }

  warmTransferCall(
    callId: string,
    targetNumber?: string | null
  ): Promise<{ call_sid: string; transfer_status: string; escalated_to: string | null }> {
    return this.request<{ call_sid: string; transfer_status: string; escalated_to: string | null }>(
      `/api/v1/calls/${encodeURIComponent(callId)}/transfer`,
      {
        method: "POST",
        body: targetNumber ? { target_number: targetNumber } : {},
      }
    );
  }

  bookCallback(callId: string, payload: CallbackCreateRequest): Promise<CallbackBooking> {
    return this.request<CallbackBooking>(
      `/api/v1/calls/${encodeURIComponent(callId)}/callbacks`,
      { method: "POST", body: payload }
    );
  }

  async listCallbacks(limit = 50): Promise<CallbackBooking[]> {
    const data = await this.request<{ callbacks?: CallbackBooking[] }>(
      `/api/v1/callbacks?limit=${limit}`
    );
    return data.callbacks ?? [];
  }

  async listDnc(limit = 100): Promise<DncEntry[]> {
    const data = await this.request<{ entries?: DncEntry[] }>(`/api/v1/dnc?limit=${limit}`);
    return data.entries ?? [];
  }

  addDnc(payload: DNCAddRequest): Promise<DncEntry & { registered?: boolean }> {
    return this.request<DncEntry & { registered?: boolean }>("/api/v1/dnc", {
      method: "POST",
      body: payload,
    });
  }

  getLatency(): Promise<LatencyStats> {
    return this.request<LatencyStats>("/api/v1/analytics/latency");
  }

  getAnalyticsOverview(): Promise<{
    crm: DashboardStats;
    latency: LatencyStats;
    architecture_version: string;
  }> {
    return this.request<{
      crm: DashboardStats;
      latency: LatencyStats;
      architecture_version: string;
    }>("/api/v1/analytics/overview");
  }

  runSimulator(payload: SimulatorRunRequest): Promise<SimulatorResult> {
    return this.request<SimulatorResult>("/api/v1/simulator/run", {
      method: "POST",
      body: payload,
      timeoutMs: 90_000,
    });
  }

  async runDiagnostics(env?: string): Promise<Record<string, unknown>> {
    const isProd = (env ?? "").toLowerCase() === "production" || (env ?? "").toLowerCase() === "prod";
    const [health, healthz, readyz, overview] = await Promise.all([
      this.getHealth(),
      this.getHealthz(),
      this.getReadyz(),
      this.getAnalyticsOverview(),
    ]);

    if (isProd) {
      return {
        health,
        healthz,
        readyz,
        overview,
        debug: { skipped: true, reason: "Debug endpoints disabled in production" },
      };
    }

    const [providers, llm, smoke] = await Promise.all([
      this.request<Record<string, unknown>>("/api/v1/debug/providers"),
      this.request<Record<string, unknown>>("/api/v1/debug/llm-test"),
      this.request<Record<string, unknown>>("/api/v1/debug/smoke-test"),
    ]);

    return { health, healthz, readyz, providers, llm, smoke, overview };
  }
}

export const apiClient = new VoiceApiClient();
