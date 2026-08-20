import * as React from "react";
import { cn } from "@/lib/utils";

function Textarea({ className, ...props }: React.TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return (
    <textarea
      className={cn(
        "flex min-h-[72px] w-full rounded-control border border-hairline bg-well px-3.5 py-2.5 text-xs text-ink-primary transition-colors duration-150 ease-detent placeholder:text-ink-muted hover:border-strong focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal focus-visible:border-signal disabled:cursor-not-allowed disabled:opacity-45",
        className
      )}
      {...props}
    />
  );
}

export { Textarea };
