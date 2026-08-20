import * as React from "react";
import { cn } from "@/lib/utils";

function Input({ className, type = "text", ...props }: React.InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      type={type}
      className={cn(
        "flex h-10 w-full rounded-control border border-hairline bg-well px-3.5 py-2 text-xs text-ink-primary transition-colors duration-150 ease-detent file:border-0 file:bg-transparent file:text-xs file:font-medium placeholder:text-ink-muted hover:border-strong focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal focus-visible:border-signal disabled:cursor-not-allowed disabled:opacity-45",
        className
      )}
      {...props}
    />
  );
}

export { Input };
