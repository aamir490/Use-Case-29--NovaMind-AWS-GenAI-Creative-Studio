export const APPROVED_SECURITY_EXCEPTION_EXPIRY = "2026-12-11T12:08:33.2484926+00:00";

export function agentCoreDeploymentEligible(
  imageUri: string | undefined,
  configuredExpiry: string | undefined,
  managedExpiryShutdownVerified: boolean,
  nowMs: number = Date.now(),
): boolean {
  const expiryMs = configuredExpiry ? Date.parse(configuredExpiry) : Number.NaN;
  return Boolean(
    imageUri &&
    managedExpiryShutdownVerified &&
    configuredExpiry === APPROVED_SECURITY_EXCEPTION_EXPIRY &&
    Number.isFinite(expiryMs) &&
    expiryMs > nowMs,
  );
}
