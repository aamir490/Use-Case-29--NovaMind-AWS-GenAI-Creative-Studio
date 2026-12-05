export interface AppConfig {
  apiBaseUrl: string;
  environment: string;
  premiumBedrockEnabled: boolean;
  cognitoRegion: string;
  cognitoUserPoolId: string;
  cognitoClientId: string;
}

const runtime = typeof window !== "undefined" ? window.NOVAMIND_CONFIG : undefined;

const requiredUrl = (value: string | undefined, name: string) => {
  if (!value) return "";
  try { new URL(value); return value.replace(/\/$/, ""); } catch { throw new Error(`${name} must be a valid URL`); }
};

export const config: AppConfig = {
  get apiBaseUrl() { return requiredUrl(runtime?.apiBaseUrl || import.meta.env.VITE_API_BASE_URL, "API endpoint"); },
  environment: runtime?.environment || import.meta.env.VITE_ENVIRONMENT || "dev",
  premiumBedrockEnabled: runtime?.premiumBedrockEnabled === true || import.meta.env.VITE_ENABLE_PREMIUM_BEDROCK === "true",
  cognitoRegion: runtime?.cognitoRegion || import.meta.env.VITE_COGNITO_REGION || "us-east-1",
  cognitoUserPoolId: runtime?.cognitoUserPoolId || import.meta.env.VITE_COGNITO_USER_POOL_ID || "",
  cognitoClientId: runtime?.cognitoClientId || import.meta.env.VITE_COGNITO_CLIENT_ID || "",
};
