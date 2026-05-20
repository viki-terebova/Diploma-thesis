import * as React from "react";
import { cn } from "@/lib/utils";

export function Input({ className, ...props }: React.InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      className={cn(
        "h-10 w-full rounded-md border border-line bg-panel px-3 text-sm text-text outline-none focus:ring-2 focus:ring-ring",
        className
      )}
      {...props}
    />
  );
}
