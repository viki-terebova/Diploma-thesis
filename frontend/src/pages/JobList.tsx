// The jobs of the queue, read-only.
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { getJobCounts, getJobs, type JobRow } from "@/api/client";
import CountButtons from "@/components/CountButtons";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { JOB_FILTERS, countOf } from "@/lib/labels";

const time = (value: string | null) => (value ? new Date(value).toLocaleString() : "");

function steps(job: JobRow): string {
  if (job.steps.length === 0) return "";
  return job.steps.length > 1 ? `${job.steps[0]}–${job.steps.at(-1)}` : String(job.steps[0]);
}

function Owner({ job }: { job: JobRow }) {
  if (job.proposal_code) return <Link className="text-primary hover:underline" to={`/proposals/${job.proposal_code}`}>{job.proposal_code}</Link>;
  if (job.change_code) return <Link className="text-primary hover:underline" to={`/changes/${job.change_code}`}>{job.change_code}</Link>;
  if (job.trigger_code) return <span>{job.trigger_code}</span>;
  return null;
}

export default function JobList() {
  const [filter, setFilter] = useState(JOB_FILTERS.length - 1);
  const state = JOB_FILTERS[filter].state;
  const jobs = useQuery({ queryKey: ["jobs", state], queryFn: () => getJobs(state), refetchInterval: 5000 });
  const counts = useQuery({ queryKey: ["job-counts"], queryFn: getJobCounts, refetchInterval: 5000 });

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-1">
        <h1 className="text-3xl font-semibold tracking-tight">Jobs</h1>
        <p className="text-sm text-muted-foreground">The work of the worker, newest first. Failed jobs are requeued with a command.</p>
      </div>
      <CountButtons label="State" chosen={filter} onChoose={setFilter}
                    options={JOB_FILTERS.map((f) => ({ label: f.label, count: countOf(counts.data, f.state ? [f.state] : []) }))} />
      {jobs.isError && <p role="alert" className="text-sm text-destructive">{jobs.error.message}</p>}
      {jobs.data && jobs.data.length > 0 && (
        <div className="rounded-xl border bg-card px-2 shadow-xs">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Job</TableHead><TableHead>Step</TableHead><TableHead>Type</TableHead><TableHead>For</TableHead>
                <TableHead>State</TableHead><TableHead>Attempts</TableHead><TableHead>Last error</TableHead>
                <TableHead>Created</TableHead><TableHead>Finished</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {jobs.data.map((j) => (
                <TableRow key={j.id}>
                  <TableCell>{j.code}</TableCell>
                  <TableCell>{steps(j)}</TableCell>
                  <TableCell className="font-mono">{j.type}</TableCell>
                  <TableCell><Owner job={j} /></TableCell>
                  <TableCell>{j.state}</TableCell>
                  <TableCell>{j.attempts} / {j.max_attempts}</TableCell>
                  <TableCell className="whitespace-normal">{j.last_error}</TableCell>
                  <TableCell>{time(j.created_at)}</TableCell>
                  <TableCell>{time(j.finished_at)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      {jobs.data?.length === 0 && <p className="text-sm text-muted-foreground">No jobs in {JOB_FILTERS[filter].label}.</p>}
    </div>
  );
}
