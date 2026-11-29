"use client";

import { motion, useReducedMotion } from "framer-motion";
import type { LucideIcon } from "lucide-react";

interface StatCardProps {
  icon: LucideIcon;
  label: string;
  value: string | number;
  sublabel?: string;
  active?: boolean;
}

export function StatCard({ icon: Icon, label, value, sublabel, active = false }: StatCardProps) {
  const prefersReducedMotion = useReducedMotion();

  return (
    <motion.div
      whileHover={prefersReducedMotion ? undefined : { y: -3 }}
      className="glass-panel group relative flex flex-col gap-2 overflow-hidden p-6"
    >
      {active && (
        <div className="absolute right-3 top-3" aria-label="Active indicator">
          <span className="relative flex h-2.5 w-2.5">
            {!prefersReducedMotion && (
              <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-75" />
            )}
            <span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-emerald-400" />
          </span>
        </div>
      )}
      <div className="w-fit rounded-lg bg-indigo-500/15 p-2 transition-colors group-hover:bg-indigo-500/25">
        <Icon className="h-5 w-5 text-indigo-300" aria-hidden="true" />
      </div>
      <div className="mt-2">
        <p className="text-sm font-medium text-zinc-300">{label}</p>
        <p className="mt-1 text-2xl font-bold tracking-tight text-white">{value}</p>
        {sublabel && (
          <p className="mt-1 text-xs font-medium uppercase tracking-wider text-zinc-400">{sublabel}</p>
        )}
      </div>
    </motion.div>
  );
}
