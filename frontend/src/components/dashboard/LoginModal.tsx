"use client";

import { useEffect, useState } from "react";
import { AlertCircle, Loader2, Lock, X } from "lucide-react";
import type { LoginRequest, UserRole } from "@/lib/types";

interface LoginModalProps {
  open: boolean;
  isNonProduction: boolean;
  onClose: () => void;
  onSubmit: (credentials: LoginRequest) => Promise<void>;
}

const ROLE_OPTIONS: UserRole[] = ["admin", "operator", "viewer"];

export function LoginModal({ open, isNonProduction, onClose, onSubmit }: LoginModalProps) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const handleFormSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!username.trim() || !password) {
      setError("Username and password are required.");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await onSubmit({ username: username.trim(), password });
      setPassword("");
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-[110] flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="login-modal-title"
        className="glass-panel w-full max-w-md space-y-5 bg-[#0e0f12]/95 p-6"
      >
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-indigo-500/20">
              <Lock className="h-4 w-4 text-indigo-300" aria-hidden="true" />
            </div>
            <div>
              <h2 id="login-modal-title" className="text-lg font-bold text-white">
                Sign In to Voice Ops
              </h2>
              <p className="text-xs text-zinc-300">
                Role-based access: viewer, operator, or admin
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close sign-in dialog"
            className="cursor-pointer rounded-lg p-1.5 text-zinc-300 hover:bg-white/10 hover:text-white"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        {isNonProduction && (
          <div className="space-y-2 rounded-xl border border-indigo-400/25 bg-indigo-500/10 p-3 text-xs text-indigo-100">
            <p className="font-semibold text-indigo-200">
              Non-production environment detected
            </p>
            <p className="text-zinc-300">
              Quick-fill a local username below and enter the configured password from your backend
              environment (<code className="font-mono">AUTH_DEMO_USERS_JSON</code> or local dev setup).
            </p>
            <div className="flex flex-wrap gap-2 pt-1">
              {ROLE_OPTIONS.map((roleName) => (
                <button
                  key={roleName}
                  type="button"
                  onClick={() => setUsername(roleName)}
                  className="cursor-pointer rounded-md border border-indigo-400/30 bg-indigo-500/20 px-2.5 py-1 text-xs font-semibold text-indigo-100 hover:bg-indigo-500/30"
                >
                  Use {roleName}
                </button>
              ))}
            </div>
          </div>
        )}

        <form onSubmit={handleFormSubmit} className="space-y-4">
          <div className="space-y-1.5">
            <label
              htmlFor="login-username"
              className="block text-xs font-semibold uppercase tracking-wider text-zinc-300"
            >
              Username
            </label>
            <input
              id="login-username"
              type="text"
              autoComplete="username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder="operator"
              className="glass-input py-2.5 text-sm"
              required
            />
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor="login-password"
              className="block text-xs font-semibold uppercase tracking-wider text-zinc-300"
            >
              Password
            </label>
            <input
              id="login-password"
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Enter password"
              className="glass-input py-2.5 text-sm"
              required
            />
          </div>

          {error && (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-lg border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-200"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" aria-hidden="true" />
              <span>{error}</span>
            </div>
          )}

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="cursor-pointer rounded-lg border border-white/15 bg-white/5 px-4 py-2 text-xs font-semibold text-zinc-200 hover:bg-white/10"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="btn-primary px-4 py-2 text-xs font-semibold"
            >
              {submitting ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                  <span>Signing in…</span>
                </>
              ) : (
                <span>Sign In</span>
              )}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
