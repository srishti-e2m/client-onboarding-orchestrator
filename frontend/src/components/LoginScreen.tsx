"use client";

import React, { useState } from "react";
import { api } from "@/lib/api";

interface AuthUser {
  id: string;
  email: string;
  full_name: string;
  role: string;
}

interface Props {
  onSignedIn: (user: AuthUser) => void;
}

export function LoginScreen({ onSignedIn }: Props) {
  const [email, setEmail] = useState("manager@fieldwork.demo");
  const [password, setPassword] = useState("FieldworkDemo!2026");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await api.login(email, password);
      onSignedIn(res.user);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not sign in.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={{ minHeight: "100vh", display: "grid", placeItems: "center", padding: 20, background: "var(--canvas)" }}>
      <div className="card card-pad stack-16" style={{ width: "min(440px, 100%)" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          <div className="brand-mark" aria-hidden="true">F</div>
          <div>
            <div className="brand-name" style={{ fontSize: 20 }}>Fieldwork</div>
            <div className="brand-tag">Client onboarding studio</div>
          </div>
        </div>

        <div>
          <div className="eyebrow">Workspace sign-in</div>
          <h1 className="serif" style={{ margin: 0, fontSize: 24 }}>Welcome back.</h1>
          <p className="small ink-2" style={{ margin: "6px 0 0" }}>
            Sign in with a demo account manager or mentor reviewer login to launch audits, review evidence, and ask follow-up questions.
          </p>
        </div>

        {error && <div className="banner banner-red small" role="alert">{error}</div>}

        <form onSubmit={handleSubmit} className="stack-12">
          <div className="field">
            <label htmlFor="login_email">Email</label>
            <input id="login_email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
          </div>
          <div className="field">
            <label htmlFor="login_password">Password</label>
            <input id="login_password" type="password" value={password} onChange={(e) => setPassword(e.target.value)} required />
          </div>
          <button type="submit" className="btn btn-primary" style={{ width: "100%" }} disabled={busy}>
            {busy ? "Signing in…" : "Sign in to workspace →"}
          </button>
        </form>

        <div className="inset small stack-8">
          <div className="tiny muted strong">DEMO CREDENTIALS</div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => { setEmail("manager@fieldwork.demo"); setPassword("FieldworkDemo!2026"); }}
            >
              Account Manager
            </button>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => { setEmail("mentor@fieldwork.demo"); setPassword("MentorView!2026"); }}
            >
              Mentor Reviewer
            </button>
          </div>
          <div className="tiny muted mono">manager@fieldwork.demo / FieldworkDemo!2026</div>
        </div>
      </div>
    </div>
  );
}
