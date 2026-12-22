"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useState, type FormEvent } from "react";
import { api, ApiError } from "@/lib/api";
import { IconCloud } from "@/components/Icons";
import { safeNextPath } from "@/lib/redirect";
import styles from "./login.module.css";


export function LoginForm() {
  const router = useRouter();
  const params = useSearchParams();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!username || !password) {
      setError("Enter your username and password.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await api.login(username, password);
      // Only same-origin paths; validated at submit time (needs window.location).
      router.replace(safeNextPath(params.get("next"), window.location.origin));
    } catch (err) {
      setBusy(false);
      if (err instanceof ApiError) {
        if (err.status === 401) setError("Incorrect username or password.");
        else if (err.status === 429) setError("Too many attempts. Please wait a few minutes and try again.");
        else if (err.status === 0) setError(err.message);
        else setError(err.detail || `Sign-in failed (${err.status}).`);
      } else {
        setError("Sign-in failed.");
      }
    }
  };

  return (
    <form className={`card ${styles.card}`} onSubmit={submit} noValidate>
      <div className={styles.brand}>
        <IconCloud width={30} height={30} />
        <h1>HomeCloud</h1>
      </div>
      <p className="muted small" style={{ margin: 0 }}>
        Sign in to your home cloud.
      </p>
      <label className="field">
        Username
        <input
          className="input"
          name="username"
          autoComplete="username"
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          autoFocus
          required
        />
      </label>
      <label className="field">
        Password
        <input
          className="input"
          type="password"
          name="password"
          autoComplete="current-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          required
        />
      </label>
      {error && (
        <div className="alert alert-error" role="alert">
          {error}
        </div>
      )}
      <button type="submit" className="btn btn-primary" disabled={busy}>
        {busy ? "Signing in…" : "Sign in"}
      </button>
    </form>
  );
}
