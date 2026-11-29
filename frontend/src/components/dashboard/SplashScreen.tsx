"use client";

import { motion, useReducedMotion } from "framer-motion";
import { Mic, X } from "lucide-react";

interface SplashScreenProps {
  onDismiss?: () => void;
}

export function SplashScreen({ onDismiss }: SplashScreenProps) {
  const prefersReducedMotion = useReducedMotion();

  return (
    <motion.div
      role="status"
      aria-label="Loading voice dashboard"
      initial={{ opacity: 1 }}
      exit={{ opacity: 0 }}
      transition={{ duration: prefersReducedMotion ? 0 : 0.25, ease: "easeInOut" }}
      className="fixed inset-0 z-[100] flex flex-col items-center justify-center overflow-hidden bg-[#030303]"
    >
      {onDismiss && (
        <button
          type="button"
          onClick={onDismiss}
          aria-label="Skip loading screen"
          className="absolute right-6 top-6 flex cursor-pointer items-center gap-1.5 rounded-lg border border-white/15 bg-white/5 px-3 py-1.5 text-xs font-medium text-zinc-200 hover:bg-white/10"
        >
          <X className="h-3.5 w-3.5" aria-hidden="true" />
          Skip
        </button>
      )}
      <div className="z-10 flex flex-col items-center gap-6">
        <div className="relative flex h-20 w-20 items-center justify-center rounded-2xl border border-white/20 bg-indigo-600 shadow-2xl">
          <Mic className="h-10 w-10 text-white" aria-hidden="true" />
        </div>
        <div className="space-y-2 text-center">
          <h1 className="text-3xl font-bold tracking-tighter text-white">AI CALLING AGENT</h1>
          <p className="text-xs font-semibold uppercase tracking-[0.25em] text-zinc-300">
            Bilingual Voice AI Platform
          </p>
        </div>
      </div>
    </motion.div>
  );
}
