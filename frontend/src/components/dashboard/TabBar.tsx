"use client";

import { useRef } from "react";
import type { LucideIcon } from "lucide-react";
import { TabButton } from "./TabButton";

export interface TabDefinition<T extends string = string> {
  id: T;
  label: string;
  icon: LucideIcon;
}

interface TabBarProps<T extends string> {
  tabs: TabDefinition<T>[];
  activeTab: T;
  onSelect: (tab: T) => void;
}

export function TabBar<T extends string>({ tabs, activeTab, onSelect }: TabBarProps<T>) {
  const buttonRefs = useRef<Array<HTMLButtonElement | null>>([]);

  const handleKeyDown = (index: number, event: React.KeyboardEvent<HTMLButtonElement>) => {
    let nextIndex: number | null = null;
    if (event.key === "ArrowRight") {
      nextIndex = (index + 1) % tabs.length;
    } else if (event.key === "ArrowLeft") {
      nextIndex = (index - 1 + tabs.length) % tabs.length;
    } else if (event.key === "Home") {
      nextIndex = 0;
    } else if (event.key === "End") {
      nextIndex = tabs.length - 1;
    }

    if (nextIndex !== null) {
      event.preventDefault();
      const targetTab = tabs[nextIndex];
      onSelect(targetTab.id);
      buttonRefs.current[nextIndex]?.focus();
    }
  };

  return (
    <nav
      role="tablist"
      aria-label="Dashboard sections"
      className="no-scrollbar flex overflow-x-auto border-b border-white/10"
    >
      {tabs.map((tab, index) => (
        <TabButton
          key={tab.id}
          ref={(el) => {
            buttonRefs.current[index] = el;
          }}
          id={tab.id}
          label={tab.label}
          icon={tab.icon}
          active={activeTab === tab.id}
          onClick={(id) => onSelect(id as T)}
          onKeyDown={(e) => handleKeyDown(index, e)}
        />
      ))}
    </nav>
  );
}
