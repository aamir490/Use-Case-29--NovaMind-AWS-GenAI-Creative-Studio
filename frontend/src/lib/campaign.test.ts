import { afterEach, describe, expect, it, vi } from "vitest";
import { approveCampaign, changeCampaign, createCampaign, getCampaignCapabilities } from "@/lib/api";

describe("campaign API contracts", () => {
  afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals(); });
  it("uses a stable caller-provided idempotency key and no caller identity field", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "https://studio.example.test");
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ campaign: { id: "cmp_test" } }), { status: 201 }));
    vi.stubGlobal("fetch", fetchMock);
    await createCampaign("Launch campaign", "jwt", "create-key-1");
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("https://studio.example.test/v1/campaigns");
    expect(new Headers(init.headers).get("Idempotency-Key")).toBe("create-key-1");
    expect(new Headers(init.headers).get("Authorization")).toBe("Bearer jwt");
    expect(JSON.parse(String(init.body))).toEqual({ objective: "Launch campaign" });
  });
  it("binds approval to the exact version, amount and expiry", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "https://studio.example.test");
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ approval: {} }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    await approveCampaign("cmp_id", "jwt", 2, 300000, 1800000000, "approval-key-1");
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toContain("/cmp_id/approve");
    expect(JSON.parse(String(init.body))).toEqual({ expected_plan_version: 2, max_budget_micro_usd: 300000, expires_at: 1800000000 });
  });
  it("reports disabled execution without inventing a result", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "https://studio.example.test");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ control_enabled: false, execution_enabled: false, max_budget_micro_usd: 1000000 }), { status: 200 })));
    expect((await getCampaignCapabilities("jwt")).execution_enabled).toBe(false);
  });
  it("surfaces cancellation failure instead of faking state", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "https://studio.example.test");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ error: { message: "Denied" } }), { status: 403 })));
    await expect(changeCampaign("cmp_id", "jwt", "cancel", {})).rejects.toThrow("Denied");
  });
});
