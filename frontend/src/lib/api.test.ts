import { afterEach, describe, expect, it, vi } from "vitest";
import { downloadJobImage, getAdminOverview, getGalleryPreviews, getUsage, submitGeneration, uploadImage } from "@/lib/api";

describe("generation API", () => {
  afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals(); });

  it("loads gallery URLs sequentially and preserves successful previews after one failed request", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "https://studio.example.test");
    let active = 0; let maxActive = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      active++; maxActive = Math.max(active, maxActive);
      await Promise.resolve(); active--;
      const id = String(input).split("/").at(-2);
      return id === "job-b" ? new Response("", { status: 503 }) : new Response(JSON.stringify({ previews: [`https://private/${id}`], downloads: [] }), { status: 200 });
    }));
    const result = await getGalleryPreviews(["job-a", "job-b", "job-c"], "test-jwt");
    expect(maxActive).toBe(1);
    expect(result.entries).toEqual([["job-a", "https://private/job-a"], ["job-c", "https://private/job-c"]]);
    expect(result.failures).toEqual(["job-b"]);
  });

  it("requests a fresh signed attachment URL for download", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "https://studio.example.test");
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ downloads: ["https://bucket.example.test/attachment"], previews: ["https://bucket.example.test/inline"] }), { status: 200 }));
    const assign = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("window", { location: { assign } });
    await downloadJobImage("job_1", "test-jwt");
    expect(fetchMock.mock.calls[0][0]).toBe("https://studio.example.test/v1/jobs/job_1/download");
    expect(new Headers(fetchMock.mock.calls[0][1].headers).get("Authorization")).toBe("Bearer test-jwt");
    expect(assign).toHaveBeenCalledWith("https://bucket.example.test/attachment");
  });

  it("returns a queued job and sends auth and idempotency headers", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "https://studio.example.test");
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ job_id: "job_1", status: "QUEUED", request_id: "req_1", created_at: "now", updated_at: "now" }), { status: 202 }));
    vi.stubGlobal("fetch", fetchMock);
    const result = await submitGeneration({ operation: "text_to_image", model: "flux-1-schnell", prompt: "A red boat" }, "test-jwt", "idem-1");
    expect(result.job_id).toBe("job_1");
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("https://studio.example.test/v1/jobs");
    expect(new Headers(init.headers).get("Authorization")).toBe("Bearer test-jwt");
    expect(new Headers(init.headers).get("Idempotency-Key")).toBe("idem-1");
  });

  it("surfaces safe API error messages", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "https://studio.example.test");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ error: { code: "QUOTA_EXCEEDED", message: "Daily quota reached" } }), { status: 429 })));
    await expect(submitGeneration({ operation: "text_to_image", model: "flux-1-schnell", prompt: "A red boat" }, "token", "idem-2")).rejects.toThrow("Daily quota reached");
  });

  it("uploads directly to the signed object URL without forwarding the Cognito token", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "https://studio.example.test");
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ key: "users/u/inputs/a.png", upload: { url: "https://bucket.example.test", fields: { key: "users/u/inputs/a.png", policy: "signed" } } }), { status: 201 }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    const file = new File([new Uint8Array([1, 2, 3])], "a.png", { type: "image/png" });
    await expect(uploadImage(file, "private-jwt")).resolves.toBe("users/u/inputs/a.png");
    expect(new Headers(fetchMock.mock.calls[0]?.[1]?.headers).get("Authorization")).toBe("Bearer private-jwt");
    expect(new Headers(fetchMock.mock.calls[1]?.[1]?.headers).get("Authorization")).toBeNull();
    expect(fetchMock.mock.calls[1]?.[1]?.body).toBeInstanceOf(FormData);
  });

  it("calls authenticated usage and admin endpoints and exposes no token in the URL", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "https://studio.example.test");
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ month: "2026-12", estimated_cost_microusd: 636, status_counts: {} }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    await getUsage("user-jwt");
    await getAdminOverview("admin-jwt");
    expect(fetchMock.mock.calls.map(call => call[0])).toEqual(["https://studio.example.test/v1/usage", "https://studio.example.test/v1/admin/overview"]);
    expect(new Headers(fetchMock.mock.calls[0]?.[1]?.headers).get("Authorization")).toBe("Bearer user-jwt");
    expect(new Headers(fetchMock.mock.calls[1]?.[1]?.headers).get("Authorization")).toBe("Bearer admin-jwt");
  });
});
