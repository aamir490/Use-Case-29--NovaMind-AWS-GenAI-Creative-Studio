export type StudioView = "agent" | "generation" | "editing" | "gallery" | "usage" | "admin";
export type Operation = "text_to_image" | "image_to_image" | "premium_edit";
export type JobStatus = "QUEUED" | "PROCESSING" | "SUCCEEDED" | "FAILED" | "CANCELLED";

export interface GenerationJobRequest {
  operation: Operation;
  model: "flux-1-schnell" | "flux-2-klein-4b" | "bedrock-premium";
  prompt: string;
  negative_prompt?: string;
  source_object_key?: string;
  mask_object_key?: string;
  width?: number;
  height?: number;
  metadata?: Record<string, string>;
}

export interface JobSummary {
  job_id: string;
  status: JobStatus;
  request_id: string;
  created_at: string;
  updated_at: string;
}
