import * as React from "react";
import { cn } from "@/lib/utils";

function Avatar({ className, alt = "", ...props }: React.ImgHTMLAttributes<HTMLImageElement> & { alt?: string }) {
  return (
    <div
      className={cn(
        "relative flex h-10 w-10 shrink-0 overflow-hidden rounded-control border border-hairline bg-well",
        className
      )}
    >
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        alt={alt}
        className="aspect-square h-full w-full object-cover"
        {...props}
      />
    </div>
  );
}

export { Avatar };
