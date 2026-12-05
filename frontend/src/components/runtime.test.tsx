import { describe, expect, it } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { RuntimeErrorBoundary } from "@/components/RuntimeErrorBoundary";
import { LandingScreen } from "@/components/LandingScreen";
import { DeveloperCredit } from "@/components/DeveloperCredit";
import { BRANDING } from "@/lib/branding";
import { currentSession, isCognitoConfigured } from "@/lib/auth";

describe("frontend runtime recovery", () => {
  it("switches to the generic recovery screen after a render error", () => {
    expect(RuntimeErrorBoundary.getDerivedStateFromError()).toEqual({ hasError: true });
  });

  it("renders public preview mode without Cognito and resolves an anonymous session", async () => {
    expect(isCognitoConfigured()).toBe(false);
    await expect(currentSession()).resolves.toBeNull();
  });

  it("renders the public landing content with an explicit Cognito setup notice", () => {
    const markup = renderToStaticMarkup(createElement(LandingScreen, { onContinue: () => undefined, authConfigured: false, theme: "dark", onToggleTheme: () => undefined }));
    expect(markup).toContain("Imagine beyond");
    expect(markup).toContain("Cognito authentication is not configured.");
    expect(markup).toContain("flux-villa-original.jpg");
  });

  it("uses configured social links with safe new-tab attributes", () => {
    const markup = renderToStaticMarkup(createElement(DeveloperCredit));
    expect(markup).toContain("Designed &amp; Engineered by Aamir Imran Ahmed");
    expect(markup).toContain(BRANDING.linkedin);
    expect(markup).toContain(BRANDING.github);
    expect(markup.match(/target="_blank" rel="noopener noreferrer"/g)).toHaveLength(2);
  });
});
