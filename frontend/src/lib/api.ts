import type { GenerationJobRequest, JobSummary } from "@/types";
import { config } from "@/lib/config";

export interface UploadTicket { key: string; upload: { url: string; fields: Record<string, string> }; }
export interface JobDetail extends JobSummary { attempts?: number; error_code?: string | null; output_object_keys?: string[]; }
export interface UsageSummary { month: string; daily_limit: number; daily_jobs: number; completed_jobs: number; estimated_cost_microusd: number; providers: Record<string, number>; }
export interface AdminOverview { month: string; usage: { completed_jobs: number; estimated_cost_microusd: number; providers: Record<string, number> }; status_counts: Record<string, number>; recent_jobs: Array<JobDetail & { user_id: string; model: string; provider?: string; estimated_cost_microusd?: number }>; }
async function api<T>(path: string, token: string, init: RequestInit = {}): Promise<T> {
  if (!config.apiBaseUrl) throw new Error("The NovaMind API endpoint is not configured.");
  const response = await fetch(`${config.apiBaseUrl}${path}`, { ...init, headers: { Authorization: `Bearer ${token}`, ...(init.body ? { "Content-Type": "application/json" } : {}), ...init.headers } });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload?.error?.message || `Request failed (${response.status})`);
  return payload as T;
}
export async function uploadImage(file: File, token: string): Promise<string> {
  const ticket = await api<UploadTicket>("/v1/uploads", token, { method: "POST", body: JSON.stringify({ filename: file.name, content_type: file.type, size_bytes: file.size }) });
  const form = new FormData();
  Object.entries(ticket.upload.fields).forEach(([key, value]) => form.append(key, value));
  form.append("file", file);
  const uploaded = await fetch(ticket.upload.url, { method: "POST", body: form });
  if (!uploaded.ok) throw new Error("Image upload failed. Please try again.");
  return ticket.key;
}
export function submitGeneration(request: GenerationJobRequest, token: string, idempotencyKey: string) {
  return api<JobSummary>("/v1/jobs", token, { method: "POST", headers: { "Idempotency-Key": idempotencyKey }, body: JSON.stringify(request) });
}
export function getJob(jobId: string, token: string) { return api<JobDetail>(`/v1/jobs/${encodeURIComponent(jobId)}`, token); }
export function getHistory(token: string) { return api<{ jobs: JobDetail[] }>("/v1/jobs?limit=100", token); }
export function getDownloads(jobId: string, token: string) { return api<{ downloads: string[]; previews?: string[] }>(`/v1/jobs/${encodeURIComponent(jobId)}/download`, token); }
export async function getGalleryPreviews(jobIds: string[], token: string) {
  const entries: [string, string][] = [];
  const failures: string[] = [];
  // Keep signed URL requests below API Gateway's burst limit and isolate failures per image.
  for (const jobId of jobIds) {
    try { const links = await getDownloads(jobId, token); entries.push([jobId, links.previews?.[0] || links.downloads[0] || ""]); }
    catch { failures.push(jobId); }
  }
  return { entries, failures };
}
export async function downloadJobImage(jobId: string, token: string) {
  const { downloads } = await getDownloads(jobId, token);
  if (!downloads[0]) throw new Error("This image is not available for download.");
  window.location.assign(downloads[0]);
}
export function deleteJob(jobId: string, token: string) { return api<{ deleted: boolean }>(`/v1/jobs/${encodeURIComponent(jobId)}`, token, { method: "DELETE" }); }
export function getUsage(token: string) { return api<UsageSummary>("/v1/usage", token); }
export function getAdminOverview(token: string) { return api<AdminOverview>("/v1/admin/overview", token); }

export interface CampaignCapabilities { control_enabled: boolean; execution_enabled: boolean; max_budget_micro_usd: number; }
export interface CampaignState {
  id: string; objective: string; status: string; version: number; plan_version: number;
  plan: { goal: string; tasks: Array<{ objective: string; success_criterion: string }> } | null;
  expires_at: number; expired: boolean; held_micro_usd: number; model_calls: number; tool_calls: number;
  approval: { status: string; plan_version: number; max_budget: number; expires_at: number; tools: string[] } | null;
  actions: Array<{ id: string; tool: string; status: string; summary?: string; job_id?: string }>;
  asset_job_ids: string[]; questions: string[]; selected: string | null; execution_enabled: boolean;
  evaluations: Array<{ evaluation_id: string; job_id: string; scores: Record<string, number>; evidence: string[]; recommendations: string[]; uncertainties: string[] }>;
}
const campaignPath = (id: string) => `/v1/campaigns/${encodeURIComponent(id)}`;
export const getCampaignCapabilities = (token: string) => api<CampaignCapabilities>("/v1/campaigns", token);
export const createCampaign = (objective: string, token: string, key: string) => api<{ campaign: CampaignState }>("/v1/campaigns", token, { method: "POST", headers: { "Idempotency-Key": key }, body: JSON.stringify({ objective }) });
export const getCampaign = (id: string, token: string) => api<{ campaign: CampaignState }>(campaignPath(id), token);
export const approveCampaign = (id: string, token: string, plan: number, budget: number, expiry: number, key: string) => api<{ approval: NonNullable<CampaignState["approval"]> }>(`${campaignPath(id)}/approve`, token, { method: "POST", headers: { "Idempotency-Key": key }, body: JSON.stringify({ expected_plan_version: plan, max_budget_micro_usd: budget, expires_at: expiry }) });
export const rejectCampaign = (id: string, token: string, plan: number) => api<{ status: string }>(`${campaignPath(id)}/reject`, token, { method: "POST", body: JSON.stringify({ expected_plan_version: plan }) });
export const changeCampaign = (id: string, token: string, operation: "answer" | "cancel" | "observe", payload: Record<string, string>) => api<{ campaign: CampaignState }>(`${campaignPath(id)}/${operation}`, token, { method: "POST", body: JSON.stringify(payload) });
