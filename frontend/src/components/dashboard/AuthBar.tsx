"use client";

import { LogIn, LogOut, Shield } from "lucide-react";
import type { AuthUser } from "@/lib/types";
import { cn } from "@/lib/utils";

interface AuthBarProps {
  user: AuthUser | null;
  onOpenLogin: () => void;
  onLogout: () => void;
}

export function AuthBar({ user, onOpenLogin, onLogout }: AuthBarProps) {
  if (!user) {
    return (
      <button
        type="button"
        onClick={onOpenLogin}
        className="inline-flex cursor-pointer items-center gap-2 rounded-lg border border-indigo-400/40 bg-indigo-500/15 px-3 py-1.5 text-xs font-semibold text-indigo-200 transition-colors hover:bg-indigo-500/25"
      >
        <LogIn className="h-3.5 w-3.5" aria-hidden="true" />
        <span>Sign In</span>
      </button>
    );
  }

  return (
    <div className="flex items-center gap-2">
      <div className="glass-pill flex items-center gap-2 px-3 py-1.5">
        <Shield className="h-3.5 w-3.5 text-indigo-300" aria-hidden="true" />
        <span className="text-xs font-semibold text-white">{user.username}</span>
        <span
          className={cn(
            "badge-pill",
            user.role === "admin" && "bg-emerald-500/20 text-emerald-300",
            user.role === "operator" && "bg-indigo-500/20 text-indigo-200",
            user.role === "viewer" && "bg-zinc-500/25 text-zinc-200"
          )}
        >
          {user.role}
        </span>
      </div>
      <button
        type="button"
        onClick={onLogout}
        aria-label="Sign out"
        className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-white/15 bg-white/5 px-2.5 py-1.5 text-xs font-medium text-zinc-200 transition-colors hover:bg-white/10"
      >
        <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
        <span className="hidden sm:inline">Sign Out</span>
      </button>
    </div>
  );
}
