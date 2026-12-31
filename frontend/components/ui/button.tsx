import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-control text-[13px] font-medium transition-[background-color,border-color,color,transform,opacity] duration-150 ease-detent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal focus-visible:ring-offset-2 focus-visible:ring-offset-void disabled:pointer-events-none disabled:opacity-45",
  {
    variants: {
      variant: {
        primary:
          "bg-signal text-signal-ink font-semibold hover:bg-signal-hover active:translate-y-[1px] border border-transparent",
        ghost:
          "bg-transparent border border-strong text-ink-primary hover:bg-raised hover:border-ink-muted",
        destructive:
          "bg-state-error text-void font-semibold hover:opacity-90 border border-transparent",
        icon:
          "rounded-control p-2 bg-well border border-hairline text-ink-secondary hover:bg-raised hover:border-strong hover:text-ink-primary",
      },
      size: {
        default: "px-4 py-2.5",
        sm: "px-3 py-1.5 text-xs",
        lg: "px-6 py-3 text-sm",
        icon: "h-9 w-9",
      },
    },
    defaultVariants: {
      variant: "primary",
      size: "default",
    },
  }
);

function Button({
  className,
  variant,
  size,
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> &
  VariantProps<typeof buttonVariants>) {
  return (
    <button
      className={cn(buttonVariants({ variant, size, className }))}
      {...props}
    />
  );
}

export { Button, buttonVariants };
