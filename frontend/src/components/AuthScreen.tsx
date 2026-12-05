import { useState } from "react";
import { motion } from "motion/react";
import { ArrowLeft, Moon, ShieldCheck, Sparkles, Sun } from "lucide-react";
import { AuroraBackdrop } from "@/components/AuroraBackdrop";
import { BrandLogo } from "@/components/BrandLogo";
import { confirmSignUp, isCognitoConfigured, signIn, signUp } from "@/lib/auth";

export function AuthScreen({ onSignedIn, theme, onToggleTheme, onBack }: { onSignedIn: (user: Awaited<ReturnType<typeof signIn>>) => void; theme: "light" | "dark"; onToggleTheme: () => void; onBack: () => void }) {
  const authConfigured = isCognitoConfigured();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(form: FormData) {
    setBusy(true); setError("");
    const username = String(form.get("username") || "");
    try {
      if (confirming) {
        await confirmSignUp(username, String(form.get("code") || ""));
        setConfirming(false); setMode("login"); setError("Email verified. Sign in to continue.");
      } else if (mode === "register") {
        await signUp(username, String(form.get("email") || ""), String(form.get("password") || ""));
        setConfirming(true); setError("Account created. Enter the verification code sent to your email.");
      } else onSignedIn(await signIn(username, String(form.get("password") || "")));
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Authentication failed."); }
    finally { setBusy(false); }
  }
  return <main className="auth-shell">
    <AuroraBackdrop/>
    <div className="auth-topbar"><button className="text-action" onClick={onBack}><ArrowLeft size={17}/> Back to home</button><button className="theme-toggle" aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"} onClick={onToggleTheme}>{theme === "dark" ? <Sun size={18}/> : <Moon size={18}/>}</button></div>
    <section className="auth-art"><div className="auth-art-copy"><span className="eyebrow">NOVAMIND AI / CREATIVE INTELLIGENCE</span><h1>Welcome to<br/><span className="gradient-text">what's next.</span></h1><p>A private creative workspace for every version of your vision.</p></div><figure className="auth-preview"><img src="/demo/flux-villa-original.jpg" alt="Mountain villa artwork created with FLUX.1"/><figcaption><Sparkles size={15}/> MADE WITH FLUX.1 SCHNELL</figcaption></figure><span className="auth-art-footer">Imagine. Create. Reimagine.</span></section>
    <section className="auth-form-wrap"><motion.form key={mode + String(confirming)} initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} onSubmit={event => { event.preventDefault(); void submit(new FormData(event.currentTarget)); }} className="auth-form">
      <div className="wordmark"><BrandLogo/></div>
      <span className="eyebrow">YOUR CREATIVE WORKSPACE</span>
      <h2>{confirming ? "Verify your email." : mode === "login" ? "Welcome back." : "Create your account."}</h2>
      <p className="muted">{confirming ? "Enter the code sent by Cognito to finish registration." : mode === "login" ? "Sign in to continue creating." : "Your private studio starts here."}</p>
      {!authConfigured && <p className="auth-config-notice" role="status"><ShieldCheck size={17}/> Cognito is not configured. Sign in and account creation require a User Pool and app client.</p>}
      <label>Username<input name="username" autoComplete="username" required disabled={!authConfigured}/></label>
      {mode === "register" && !confirming && <label>Email<input name="email" type="email" autoComplete="email" required disabled={!authConfigured}/></label>}
      {confirming ? <label>Verification code<input name="code" inputMode="numeric" autoComplete="one-time-code" required disabled={!authConfigured}/></label> : <label>Password<input name="password" type="password" autoComplete={mode === "login" ? "current-password" : "new-password"} minLength={12} required disabled={!authConfigured}/></label>}
      {error && <p className="notice" role="status">{error}</p>}
      <button className="primary-button full" disabled={busy || !authConfigured}>{busy ? "Please wait…" : confirming ? "Verify email" : mode === "login" ? "Sign in" : "Create account"}</button>
      {!confirming && <p className="auth-switch">{mode === "login" ? "New to NovaMind?" : "Already have an account?"} <button type="button" disabled={!authConfigured} onClick={() => { setError(""); setMode(mode === "login" ? "register" : "login"); }}>{mode === "login" ? "Create account" : "Sign in"}</button></p>}
      <p className="privacy-note">Images are sent to Cloudflare for AI processing only after you submit a generation or edit.</p>
    </motion.form></section>
  </main>;
}
