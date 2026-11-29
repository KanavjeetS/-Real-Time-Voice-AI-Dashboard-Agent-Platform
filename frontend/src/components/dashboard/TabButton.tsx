"use client";

import { forwardRef } from "react";
import { motion, useReducedMotion } from "framer-motion";
import type { LucideIcon } from "lucide-react";
import { cn } from "@/lib/utils";

interface TabButtonProps {
  id: string;
  label: string;
  icon: LucideIcon;
  active: boolean;
  onClick: (id: string) => void;
  onKeyDown?: (event: React.KeyboardEvent<HTMLButtonElement>) => void;
}

export const TabButton = forwardRef<HTMLButtonElement, TabButtonProps>(function TabButton(
  { id, label, icon: Icon, active, onClick, onKeyDown },
  ref
) {
  const prefersReducedMotion = useReducedMotion();

  return (
    <button
      ref={ref}
      id={`tab-${id}`}
      type="button"
      role="tab"
      aria-selected={active}
      aria-controls={`panel-${id}`}
      tabIndex={active ? 0 : -1}
      onClick={() => onClick(id)}
      onKeyDown={onKeyDown}
      className={cn(
        "relative flex shrink-0 cursor-pointer items-center gap-2 px-5 py-3.5 text-sm font-medium transition-colors",
        active ? "text-indigo-300" : "text-zinc-300 hover:text-white"
      )}
    >
      <Icon className="h-4 w-4" aria-hidden="true" />
      <span>{label}</span>
      {active &&
        (prefersReducedMotion ? (
          <div className="absolute bottom-0 left-0 right-0 h-0.5 bg-indigo-400" />
        ) : (
          <motion.div
            layoutId="tab-underline"
            className="absolute bottom-0 left-0 right-0 h-0.5 bg-indigo-400"
          />
        ))}
    </button>
  );
});
