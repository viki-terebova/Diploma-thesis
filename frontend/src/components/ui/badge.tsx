import * as React from "react";
import { cn } from "@/lib/utils";

export function Badge({ className, ...props }: React.HTMLAttributes<HTMLSpanElement>) {
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-md border border-line bg-[rgba(224,180,78,0.1)] px-2 py-1 text-xs font-semibold text-text",
        className
      )}
      {...props}
    />
  );
}
