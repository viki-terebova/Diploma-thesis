// The allowed models of the configuration, read-only.
import { useQuery } from "@tanstack/react-query";
import { getModels } from "@/api/client";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { locationLabel, modelStepsLabel } from "@/lib/labels";

const price = (value: number | null) => (value === null ? "—" : String(value));

export default function ModelList() {
  const models = useQuery({ queryKey: ["models"], queryFn: getModels });
  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-1">
        <h1 className="text-3xl font-semibold tracking-tight">Models</h1>
        <p className="text-sm text-muted-foreground">The models Ariadne may use. They are changed in the configuration file.</p>
      </div>
      {models.isError && <p role="alert" className="text-sm text-destructive">{models.error.message}</p>}
      {models.data && (
        <div className="rounded-xl border bg-card px-2 shadow-xs">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Model</TableHead><TableHead>Runs</TableHead><TableHead>Allowed for</TableHead>
                <TableHead>Default for</TableHead><TableHead>Input, per million tokens</TableHead>
                <TableHead>Output, per million tokens</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {models.data.map((m) => (
                <TableRow key={m.name}>
                  <TableCell className="font-mono">{m.name}</TableCell>
                  <TableCell>{locationLabel(m.location)}</TableCell>
                  <TableCell>{modelStepsLabel(m.steps)}</TableCell>
                  <TableCell>{m.default_for.length > 0 ? modelStepsLabel(m.default_for) : "—"}</TableCell>
                  <TableCell>{price(m.price_input_per_million_tokens)}</TableCell>
                  <TableCell>{price(m.price_output_per_million_tokens)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </div>
  );
}
