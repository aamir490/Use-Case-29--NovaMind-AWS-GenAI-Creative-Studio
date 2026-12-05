import { BRANDING } from "@/lib/branding";

export function BrandLogo({ compact = false }: { compact?: boolean }) {
  return <img className={compact ? "brand-logo compact" : "brand-logo"} src={BRANDING.logo} alt="NovaMind AI" />;
}
