"use client";

import { FormEvent, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { createDemoSession } from "@/services/demo-auth";

type AuthMode = "login" | "signup" | "forgot-password";

const copy: Record<AuthMode, { eyebrow: string; heading: string; description: string; button: string }> = {
  login: { eyebrow: "WELCOME BACK", heading: "Sign in to ReturnIQ", description: "Your clearer view of the world is just a step away.", button: "Sign in" },
  signup: { eyebrow: "GET STARTED", heading: "Create your account", description: "Join a more connected way of seeing the world.", button: "Create account" },
  "forgot-password": { eyebrow: "ACCOUNT RECOVERY", heading: "Reset your password", description: "Enter your email and we’ll help you get back in.", button: "Send reset instructions" },
};

function Brand() {
  return <Link className="brand" href="/" aria-label="ReturnIQ home"><span className="brand-mark" aria-hidden="true">R</span><span>Return<span className="brand-accent">IQ</span></span></Link>;
}

export function BackToHome() {
  const router = useRouter();
  return (
    <button className="back-home" type="button" onClick={() => {
      if (window.history.length > 1) router.back();
      else router.push("/");
    }}>
      <span aria-hidden="true">←</span> Back to Home
    </button>
  );
}

export default function AuthForm({ mode }: { mode: AuthMode }) {
  const [showPassword, setShowPassword] = useState(false);
  const [notice, setNotice] = useState("");
  const content = copy[mode];
  const router = useRouter();

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const formData = new FormData(event.currentTarget);

    if (mode === "login") {
      const email = String(formData.get("email") ?? "").trim();
      const password = String(formData.get("password") ?? "");
      if (!email || !password) {
        setNotice("Enter an email and password to start a local demo session.");
        return;
      }
      createDemoSession(email, formData.get("remember") === "on");
      router.replace("/dashboard");
      return;
    }

    setNotice(mode === "signup"
      ? "Account creation is not integrated. No account was created; use Sign In to start a local demo session."
      : "Password recovery is not integrated. No email was sent.");
  };

  return (
    <div className="auth-page">
      <BackToHome />
      <div className="auth-shell">
        <div className="auth-brand"><Brand /></div>
        <div className="auth-card">
          <div className="auth-eyebrow"><span /> {content.eyebrow}</div>
          <h1>{content.heading}</h1>
          <p className="auth-description">{content.description}</p>
          <form onSubmit={submit}>
            {mode === "signup" && (
              <label className="form-field">
                <span>Full name</span>
                <input type="text" name="name" autoComplete="name" placeholder="Your name" required />
              </label>
            )}
            <label className="form-field">
              <span>Email address</span>
              <input type="email" name="email" autoComplete="email" placeholder="you@company.com" required />
            </label>
            {mode !== "forgot-password" && (
              <label className="form-field">
                <span>Password</span>
                <span className="password-wrap">
                  <input type={showPassword ? "text" : "password"} name="password" autoComplete={mode === "signup" ? "new-password" : "current-password"} placeholder="Enter your password" required />
                  <button type="button" onClick={() => setShowPassword(!showPassword)} aria-label={showPassword ? "Hide password" : "Show password"}>{showPassword ? "Hide" : "Show"}</button>
                </span>
              </label>
            )}
            {mode === "login" && (
              <div className="form-options">
                <label className="remember-option"><input type="checkbox" name="remember" /> <span>Remember me</span></label>
                <Link href="/forgot-password">Forgot password?</Link>
              </div>
            )}
            <button className="button auth-submit" type="submit">{content.button} <span aria-hidden="true">→</span></button>
          </form>
          {mode === "login" ? (
            <p className="demo-credentials">Development demo only — not production authentication. Demo credentials: <strong>xyz@returniq.demo</strong> / <strong>ReturnIQ123</strong>. Any valid email address and non-empty password starts a browser-local demo session.</p>
          ) : (
            <p className="demo-credentials">{mode === "signup" ? "Demo form only; real account creation is not integrated." : "Demo form only; real password recovery is not integrated."}</p>
          )}
          {notice && <p className="auth-notice" role="status">{notice}</p>}
          {mode === "login" && <p className="auth-switch">New to ReturnIQ? <Link href="/signup">Create an account</Link></p>}
          {mode === "signup" && <p className="auth-switch">Already have an account? <Link href="/login">Sign in</Link></p>}
          {mode === "forgot-password" && <p className="auth-switch"><Link href="/login">← Back to sign in</Link></p>}
        </div>
        <p className="auth-footer">A clearer view of what connects us.</p>
      </div>
      <div className="auth-side-note"><span className="auth-side-mark">R</span><p>See the whole picture.<br /><strong>Find what matters.</strong></p><span className="auth-side-caption">INTELLIGENCE WITHOUT BORDERS</span></div>
    </div>
  );
}
