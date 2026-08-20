"use client";

import * as React from "react";
import { cn } from "@/lib/utils";

interface TabsContextValue {
  activeTab: string;
  setActiveTab: (tab: string) => void;
}

const TabsContext = React.createContext<TabsContextValue>({
  activeTab: "",
  setActiveTab: () => {},
});

function Tabs({
  defaultValue,
  value,
  onValueChange,
  className,
  children,
  ...props
}: React.HTMLAttributes<HTMLDivElement> & {
  defaultValue?: string;
  value?: string;
  onValueChange?: (value: string) => void;
}) {
  const [activeTab, setActiveTab] = React.useState(value || defaultValue || "");

  React.useEffect(() => {
    if (value !== undefined) {
      setActiveTab(value);
    }
  }, [value]);

  const handleChange = (tab: string) => {
    setActiveTab(tab);
    onValueChange?.(tab);
  };

  return (
    <TabsContext.Provider value={{ activeTab, setActiveTab: handleChange }}>
      <div className={cn("w-full", className)} {...props}>
        {children}
      </div>
    </TabsContext.Provider>
  );
}

function TabsList({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      role="tablist"
      className={cn(
        "inline-flex flex-wrap items-center gap-1 p-1 rounded-control bg-well border border-hairline",
        className
      )}
      {...props}
    />
  );
}

function TabsTrigger({
  value,
  className,
  icon,
  children,
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> & { value: string; icon?: React.ReactNode }) {
  const { activeTab, setActiveTab } = React.useContext(TabsContext);
  const selected = activeTab === value;

  return (
    <button
      role="tab"
      type="button"
      aria-selected={selected}
      onClick={() => setActiveTab(value)}
      className={cn(
        "px-3.5 py-2 rounded-[8px] text-[11px] font-mono uppercase tracking-[0.06em] flex items-center gap-2 transition-colors duration-150 ease-detent",
        selected
          ? "bg-signal text-signal-ink font-semibold"
          : "text-ink-secondary hover:text-ink-primary hover:bg-raised",
        className
      )}
      {...props}
    >
      {icon}
      {children}
    </button>
  );
}

function TabsContent({
  value,
  className,
  children,
  ...props
}: React.HTMLAttributes<HTMLDivElement> & { value: string }) {
  const { activeTab } = React.useContext(TabsContext);

  if (activeTab !== value) return null;

  return (
    <div className={cn("mt-5", className)} role="tabpanel" {...props}>
      {children}
    </div>
  );
}

export { Tabs, TabsList, TabsTrigger, TabsContent };
