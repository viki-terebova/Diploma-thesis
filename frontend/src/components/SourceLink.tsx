// A link to the source of truth in Git, or the plain reference when no link pattern is configured.
import { cn } from "@/lib/utils";

export default function SourceLink({ href, children, className }:
  { href: string | null | undefined; children: React.ReactNode; className?: string }) {
  if (!href) return <span className={className}>{children}</span>;
  return (
    <a href={href} target="_blank" rel="noreferrer noopener"
       className={cn("text-primary underline-offset-2 hover:underline", className)}>
      {children}
    </a>
  );
}
