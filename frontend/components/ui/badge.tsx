import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const badgeVariants = cva(
  "inline-flex items-center gap-1.5 rounded-badge border px-2 py-0.5 font-mono text-[10px] font-medium uppercase tracking-[0.06em] transition-colors duration-150 ease-detent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal",
  {
    variants: {
      variant: {
        default:
          "bg-signal-wash text-signal border-[color-mix(in_srgb,var(--accent-signal)_35%,transparent)]",
        secondary:
          "border-hairline bg-well text-ink-secondary",
        success:
          "bg-[color-mix(in_srgb,var(--state-live)_14%,transparent)] text-state-live border-[color-mix(in_srgb,var(--state-live)_35%,transparent)]",
        warning:
          "bg-[color-mix(in_srgb,var(--state-warn)_14%,transparent)] text-state-warn border-[color-mix(in_srgb,var(--state-warn)_35%,transparent)]",
        destructive:
          "bg-[color-mix(in_srgb,var(--state-error)_14%,transparent)] text-state-error border-[color-mix(in_srgb,var(--state-error)_35%,transparent)]",
      },
    },
    defaultVariants: {
      variant: "default",
    },
  }
);

function Badge({
  className,
  variant,
  ...props
}: React.HTMLAttributes<HTMLDivElement> &
  VariantProps<typeof badgeVariants>) {
  return (
    <div className={cn(badgeVariants({ variant, className }))} {...props} />
  );
}

export { Badge, badgeVariants };
