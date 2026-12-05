export interface EnvironmentConfig {
  profile: string;
  region: string;
  environment: string;
  prefix: string;
  provider: "mock" | "cloudflare";
  enablePremiumBedrock: boolean;
  premiumModelArn?: string;
  cloudflareSecretArn?: string;
  monthlyBudgetUsd: number;
  budgetAlertEmail?: string;
}

export const dev: EnvironmentConfig = {
  profile: "novamind",
  region: "us-east-1",
  environment: "dev",
  prefix: "novamind-image",
  provider: "cloudflare",
  enablePremiumBedrock: false,
  premiumModelArn: undefined,
  cloudflareSecretArn: "arn:aws:secretsmanager:us-east-1:357001292388:secret:novamind-image-dev-cloudflare-V4gpvN",
  monthlyBudgetUsd: 10,
  budgetAlertEmail: process.env.NOVAMIND_BUDGET_ALERT_EMAIL,
};


