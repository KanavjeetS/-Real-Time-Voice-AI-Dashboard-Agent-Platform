import { describe, expect, it, vi } from "vitest";
import { ApiError, VoiceApiClient } from "@/lib/api";

const PERMISSION_ID = "f3123456-78ab-4cde-8f01-23456789abcd";
const AGENT_ID = "00000000-0000-0000-0000-000000000001";

function makeJsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("VoiceApiClient", () => {
  it("injects Bearer authorization header when token is set", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(
      makeJsonResponse({ entries: [{ id: "1", phone: "+15550100100" }] })
    );
    const client = new VoiceApiClient({
      baseUrl: "http://localhost:18081",
      fetchImpl: fetchMock,
    });
    client.setToken("jwt-abc");

    const entries = await client.listDnc();
    expect(entries).toHaveLength(1);
    const [, init] = fetchMock.mock.calls[0];
    expect((init?.headers as Record<string, string>).Authorization).toBe("Bearer jwt-abc");
  });

  it("parses non-JSON upstream error responses safely without SyntaxError", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(
      new Response("<html><body><h1>502 Bad Gateway</h1></body></html>", {
        status: 502,
        headers: { "Content-Type": "text/html" },
      })
    );
    const client = new VoiceApiClient({
      baseUrl: "http://localhost:18081",
      fetchImpl: fetchMock,
    });

    await expect(client.getDashboardStats()).rejects.toMatchObject({
      name: "ApiError",
      status: 502,
      message: "502 Bad Gateway",
    });
  });

  it("does not echo sensitive dial error details", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(
      makeJsonResponse({ detail: [{ msg: "Invalid phone number" }] }, 422)
    );
    const client = new VoiceApiClient({
      baseUrl: "http://localhost:18081",
      fetchImpl: fetchMock,
    });

    try {
      await client.initiateCall({ phone_number: "bad", permission_id: PERMISSION_ID, agent_id: AGENT_ID });
      expect.unreachable("Should have thrown ApiError");
    } catch (err) {
      expect(err).toBeInstanceOf(ApiError);
      expect((err as ApiError).status).toBe(422);
      expect((err as ApiError).message).toBe("Request rejected (HTTP 422).");
      expect((err as ApiError).detail).toBeUndefined();
    }
  });

  it("handles DNC, simulator, and call initiation endpoints", async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(makeJsonResponse({ phone: "+15550100100", registered: true }, 201))
      .mockResolvedValueOnce(
        makeJsonResponse({ call_sid: "OFF-1", status: "queued", mode: "offline" })
      )
      .mockResolvedValueOnce(
        makeJsonResponse({
          total_calls: 5,
          completed_calls: 5,
          task_completion_rate: 1.0,
          barge_in_count: 1,
          p50_barge_in_stop_ms: 42,
          p95_barge_in_stop_ms: 68,
          avg_stt_ms: 5,
          avg_llm_ms: 2,
          avg_tts_ms: 1,
          avg_playback_ms: 60,
          p50_total_ms: 110,
          p95_total_ms: 180,
          wall_time_seconds: 1.2,
          errors: [],
        })
      );

    const client = new VoiceApiClient({
      baseUrl: "http://localhost:18081",
      fetchImpl: fetchMock,
    });

    const added = await client.addDnc({ phone_number: "+15550100100", reason: "opt_out" });
    expect(added.registered).toBe(true);

    const call = await client.initiateCall({ phone_number: "+15550100100", permission_id: PERMISSION_ID, agent_id: AGENT_ID });
    expect(JSON.parse(String(fetchMock.mock.calls[1][1]?.body))).toEqual({ phone_number: "+15550100100", permission_id: PERMISSION_ID, agent_id: AGENT_ID });
    expect(call.call_sid).toBe("OFF-1");

    const sim = await client.runSimulator({ calls: 5, concurrency: 2, seed: 42 });
    expect(sim.task_completion_rate).toBe(1.0);
    expect(sim.p95_barge_in_stop_ms).toBe(68);
  });

  it("sends authenticated permission receipt and contact status by POST, not URL", async () => {
    const fetchMock = vi.fn<typeof fetch>()
      .mockResolvedValueOnce(makeJsonResponse({ permission_id: PERMISSION_ID, phone_last_four: "0100", agent_id: AGENT_ID, expires_at: 1798761600, review_of: null }))
      .mockResolvedValueOnce(makeJsonResponse({ phone_last_four: "0100", last_contact_ref: null, last_contact_at: null, permanent_dnc: false, pending_review: false, active_session: false }));
    const client = new VoiceApiClient({ baseUrl: "http://localhost:18081", fetchImpl: fetchMock });
    client.setToken("test-auth-token");
    expect((await client.approveContactPermission("synthetic.jwt.receipt")).permission_id).toBe(PERMISSION_ID);
    expect((await client.getContactPermissionStatus("+15550100100")).phone_last_four).toBe("0100");
    expect(fetchMock.mock.calls.map(([url, init]) => [url, init?.method, JSON.parse(String(init?.body))])).toEqual([
      ["http://localhost:18081/api/v1/contact-permissions", "POST", { receipt: "synthetic.jwt.receipt" }],
      ["http://localhost:18081/api/v1/contact-permissions/status", "POST", { phone_number: "+15550100100" }],
    ]);
    expect((fetchMock.mock.calls[0][1]?.headers as Record<string, string>).Authorization).toBe("Bearer test-auth-token");
  });

  it("loads a specific permission audit and revokes only by POST with evidence reference", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValueOnce(makeJsonResponse({ permission_id: PERMISSION_ID, phone_last_four: "0100" })).mockResolvedValueOnce(makeJsonResponse({ revoked: true }));
    const client = new VoiceApiClient({ baseUrl: "http://localhost:18081", fetchImpl: fetchMock });
    expect((await client.getContactPermissionAudit(PERMISSION_ID)).permission_id).toBe(PERMISSION_ID);
    expect((await client.revokeContactPermission(PERMISSION_ID, "case/review-1")).revoked).toBe(true);
    expect(fetchMock.mock.calls[0][1]?.method).toBe("GET");
    expect(fetchMock.mock.calls[1][0]).toBe(`http://localhost:18081/api/v1/contact-permissions/${PERMISSION_ID}/revoke`);
    expect(JSON.parse(String(fetchMock.mock.calls[1][1]?.body))).toEqual({ evidence_ref: "case/review-1" });
  });

  it("redacts potentially echoed receipt data from HTTP errors", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(makeJsonResponse({ detail: "synthetic.jwt.receipt rejected" }, 403));
    const client = new VoiceApiClient({ fetchImpl: fetchMock });
    const error = await client.approveContactPermission("synthetic.jwt.receipt").catch((err: unknown) => err);
    expect(error).toMatchObject({ name: "ApiError", status: 403, message: "Request rejected (HTTP 403)." });
    expect((error as ApiError).detail).toBeUndefined();
  });

  it("allows only signed proxy recording URLs and rejects raw Twilio URLs", () => {
    const client = new VoiceApiClient({ baseUrl: "http://localhost:18081" });

    expect(
      client.resolveRecordingUrl("/api/v1/recordings/abc-123?expires=1999999999&sig=0123456789abcdef")
    ).toBe("http://localhost:18081/api/v1/recordings/abc-123?expires=1999999999&sig=0123456789abcdef");

    expect(
      client.resolveRecordingUrl("https://api.twilio.com/2010-04-01/Accounts/AC123/Recordings/RE123.mp3")
    ).toBeNull();
  });

  it("skips /api/v1/debug/* probes when env is production", async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockImplementation(async () => makeJsonResponse({ status: "ok", env: "production" }));

    const client = new VoiceApiClient({
      baseUrl: "http://localhost:18081",
      fetchImpl: fetchMock,
    });

    const result = await client.runDiagnostics("production");
    const calledUrls = fetchMock.mock.calls.map(([url]) => String(url));

    expect(calledUrls.some((u) => u.includes("/api/v1/debug/"))).toBe(false);
    expect(result.debug).toEqual({
      skipped: true,
      reason: "Debug endpoints disabled in production",
    });
  });
});
