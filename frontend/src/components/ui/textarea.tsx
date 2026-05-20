import * as React from "react";
import { cn } from "@/lib/utils";

export function Textarea({ className, ...props }: React.TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return (
    <textarea
      className={cn(
        "min-h-32 w-full rounded-md border border-line bg-panel px-3 py-2 font-mono text-sm leading-6 text-text outline-none focus:ring-2 focus:ring-ring",
        className
      )}
      {...props}
    />
  );
}
