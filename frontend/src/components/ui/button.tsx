import * as React from "react";
import { cn } from "@/lib/utils";

type ButtonProps = React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "default" | "secondary" | "ghost" | "outline";
  size?: "default" | "sm" | "icon";
};

export function Button({ className, variant = "default", size = "default", ...props }: ButtonProps) {
  return (
    <button
      className={cn(
        "inline-flex items-center justify-center gap-2 rounded-md border text-sm font-semibold transition hover:-translate-y-0.5 focus:outline-none focus:ring-2 focus:ring-ring disabled:pointer-events-none disabled:opacity-50",
        variant === "default" && "border-transparent bg-primary text-primary-foreground shadow-[0_10px_24px_rgba(199,154,53,0.24)]",
        variant === "secondary" && "border-line bg-panel-strong text-text",
        variant === "ghost" && "border-transparent bg-transparent text-text hover:bg-panel-strong",
        variant === "outline" && "border-line bg-transparent text-text hover:bg-panel-strong",
        size === "default" && "h-10 px-4",
        size === "sm" && "h-8 px-3",
        size === "icon" && "h-9 w-9",
        className
      )}
      {...props}
    />
  );
}
