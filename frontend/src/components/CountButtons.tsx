// Filter buttons that show how many items each holds.
import { cn } from "@/lib/utils";

interface Option {
  label: string;
  count?: number;
}

export default function CountButtons({ label, options, chosen, onChoose }: {
  label: string;
  options: Option[];
  chosen: number;
  onChoose: (index: number) => void;
}) {
  return (
    <div className="flex flex-wrap gap-1" role="group" aria-label={label}>
      {options.map((option, i) => (
        <button key={option.label} type="button" aria-pressed={i === chosen} onClick={() => onChoose(i)}
                className={cn("flex items-center gap-2 rounded-full border px-3 py-1 text-sm",
                              i === chosen ? "border-primary bg-primary text-primary-foreground" : "bg-card hover:bg-accent")}>
          {option.label}
          {option.count !== undefined && (
            <span className={cn("rounded-full px-1.5 text-xs tabular-nums",
                                i === chosen ? "bg-primary-foreground/20" : "bg-muted text-muted-foreground")}>
              {option.count}
            </span>
          )}
        </button>
      ))}
    </div>
  );
}
