import * as React from "react";
import { cn } from "@/lib/utils";

interface SliderProps extends Omit<React.InputHTMLAttributes<HTMLInputElement>, "value" | "onChange"> {
  value?: number[];
  onValueChange?: (value: number[]) => void;
}

function Slider({ className, value, onValueChange, ...props }: SliderProps) {
  const handleChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const newValue = [Number(e.target.value)];
    onValueChange?.(newValue);
  };

  return (
    <input
      type="range"
      value={value?.[0] ?? props.defaultValue}
      onChange={handleChange}
      style={{ accentColor: "var(--accent-signal)" }}
      className={cn(
        "w-full h-1.5 bg-well border border-hairline rounded-[2px] cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-signal focus-visible:ring-offset-2 focus-visible:ring-offset-void",
        className
      )}
      {...props}
    />
  );
}

export { Slider };
