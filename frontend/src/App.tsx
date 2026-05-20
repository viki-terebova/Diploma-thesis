import { useEffect, useMemo, useState } from "react";
import {
  BookOpen,
  Check,
  FileClock,
  FolderKanban,
  LayoutDashboard,
  ListChecks,
  Moon,
  RefreshCw,
  Settings,
  Sun,
  X
} from "lucide-react";
import { api, DocumentationTarget, DocumentDetail, DocumentRevision, DocumentSummary, Project, Proposal, Workspace } from "./api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";

type View = "dashboard" | "proposals" | "projects" | "goals" | "documentation" | "settings";

const navItems: { id: View; label: string; icon: typeof LayoutDashboard }[] = [
  { id: "dashboard", label: "Dashboard", icon: LayoutDashboard },
  { id: "proposals", label: "Proposals", icon: ListChecks },
  { id: "projects", label: "Projects", icon: FolderKanban },
  { id: "goals", label: "Documentation goals", icon: FileClock },
  { id: "documentation", label: "Documentation", icon: BookOpen },
  { id: "settings", label: "Workspace settings", icon: Settings }
];

function statusTone(status: string) {
  if (status === "accepted") return "border-green-500/40 bg-green-500/10";
  if (status === "rejected") return "border-red-500/40 bg-red-500/10";
  if (status === "ready_for_review") return "border-accent bg-[rgba(224,180,78,0.16)]";
  return "";
}

export default function App() {
  const [theme, setTheme] = useState<"light" | "dark">(() => {
    const stored = localStorage.getItem("ariadne-theme");
    return stored === "light" || stored === "dark" ? stored : "dark";
  });
  const [view, setView] = useState<View>("dashboard");
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [targets, setTargets] = useState<DocumentationTarget[]>([]);
  const [proposals, setProposals] = useState<Proposal[]>([]);
  const [selectedProposalId, setSelectedProposalId] = useState<string>("");
  const [selectedTargetId, setSelectedTargetId] = useState<string>("");
  const [documents, setDocuments] = useState<DocumentSummary[]>([]);
  const [selectedDocumentId, setSelectedDocumentId] = useState<string>("");
  const [documentDetail, setDocumentDetail] = useState<DocumentDetail | null>(null);
  const [documentDraft, setDocumentDraft] = useState("");
  const [revisions, setRevisions] = useState<DocumentRevision[]>([]);
  const [eventTitle, setEventTitle] = useState("Configuration behavior changed");
  const [eventSummary, setEventSummary] = useState("A configuration option changed and the API documentation should be reviewed.");
  const [message, setMessage] = useState("");

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("ariadne-theme", theme);
  }, [theme]);

  async function load() {
    const [workspaceList, projectList, targetList, proposalList] = await Promise.all([
      api.workspaces(),
      api.projects(),
      api.documentationTargets(),
      api.proposals()
    ]);
    setWorkspaces(workspaceList);
    setProjects(projectList);
    setTargets(targetList);
    setProposals(proposalList);
    setSelectedProposalId((current) => current || proposalList[0]?.id || "");
    setSelectedTargetId((current) => current || targetList[0]?.id || "");
  }

  useEffect(() => {
    load().catch((error) => setMessage(error.message));
  }, []);

  useEffect(() => {
    if (!selectedTargetId) return;
    api
      .documents(selectedTargetId)
      .then((items) => {
        setDocuments(items);
        setSelectedDocumentId((current) => current || items[0]?.document_external_id || "");
      })
      .catch((error) => setMessage(error.message));
  }, [selectedTargetId]);

  useEffect(() => {
    if (!selectedTargetId || !selectedDocumentId) return;
    Promise.all([api.document(selectedTargetId, selectedDocumentId), api.revisions(selectedTargetId, selectedDocumentId)])
      .then(([doc, revisionList]) => {
        setDocumentDetail(doc);
        setDocumentDraft(doc.content);
        setRevisions(revisionList);
      })
      .catch((error) => setMessage(error.message));
  }, [selectedTargetId, selectedDocumentId]);

  const selectedProposal = useMemo(
    () => proposals.find((proposal) => proposal.id === selectedProposalId) ?? proposals[0],
    [proposals, selectedProposalId]
  );
  const openProposals = proposals.filter((proposal) => proposal.status === "ready_for_review").length;
  const acceptedProposals = proposals.filter((proposal) => proposal.status === "accepted").length;

  async function createAndProcessDemoEvent() {
    if (!projects[0]) return;
    setMessage("");
    const sourceEvent = await api.createSourceEvent(projects[0].id, eventTitle, eventSummary);
    const proposal = await api.processSourceEvent(sourceEvent.id);
    await load();
    setSelectedProposalId(proposal.id);
    setView("proposals");
  }

  async function review(action: "accept" | "reject") {
    if (!selectedProposal) return;
    const updated = action === "accept" ? await api.acceptProposal(selectedProposal.id) : await api.rejectProposal(selectedProposal.id);
    setProposals((items) => items.map((item) => (item.id === updated.id ? updated : item)));
    setSelectedProposalId(updated.id);
    if (action === "accept" && selectedTargetId && selectedDocumentId) {
      const revisionList = await api.revisions(selectedTargetId, selectedDocumentId);
      setRevisions(revisionList);
    }
  }

  async function saveDocument() {
    if (!selectedTargetId || !selectedDocumentId) return;
    const updated = await api.updateDocument(selectedTargetId, selectedDocumentId, documentDraft);
    setDocumentDetail(updated);
    setDocumentDraft(updated.content);
    setRevisions(await api.revisions(selectedTargetId, selectedDocumentId));
  }

  return (
    <main className="min-h-screen p-4 text-text md:p-8">
      <div className="mx-auto flex w-full max-w-7xl flex-col overflow-hidden rounded-[18px] border border-line bg-panel shadow-ariadne backdrop-blur md:min-h-[calc(100vh-4rem)] md:flex-row">
        <aside className="border-b border-line p-4 md:w-72 md:border-b-0 md:border-r">
          <div className="mb-6 flex items-center gap-3 rounded-lg bg-[var(--brand-surface)] p-3">
            <img
              className="h-14 w-14 object-contain"
              src={theme === "dark" ? "/assets/ariadne-logo-dark.png" : "/assets/ariadne-logo-light.png"}
              alt="Ariadne logo"
            />
            <div>
              <h1 className="text-2xl font-semibold tracking-normal">Ariadne</h1>
              <p className="text-sm text-muted">Documentation maintenance</p>
            </div>
          </div>
          <nav className="grid gap-1">
            {navItems.map((item) => {
              const Icon = item.icon;
              return (
                <button
                  key={item.id}
                  className={cn(
                    "flex h-10 items-center gap-3 rounded-md px-3 text-left text-sm font-semibold text-muted transition hover:bg-panel-strong hover:text-text",
                    view === item.id && "bg-panel-strong text-text"
                  )}
                  onClick={() => setView(item.id)}
                >
                  <Icon className="h-4 w-4" />
                  {item.label}
                </button>
              );
            })}
          </nav>
          <div className="mt-6 flex gap-2">
            <Button variant="outline" size="icon" onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>
              {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </Button>
            <Button variant="outline" size="icon" onClick={() => load().catch((error) => setMessage(error.message))}>
              <RefreshCw className="h-4 w-4" />
            </Button>
          </div>
        </aside>

        <section className="flex-1 overflow-auto p-4 md:p-6">
          {message && <div className="mb-4 rounded-md border border-red-500/30 bg-red-500/10 p-3 text-sm">{message}</div>}
          {view === "dashboard" && (
            <Dashboard
              openProposals={openProposals}
              acceptedProposals={acceptedProposals}
              targetCount={targets.length}
              proposals={proposals}
              eventTitle={eventTitle}
              eventSummary={eventSummary}
              setEventTitle={setEventTitle}
              setEventSummary={setEventSummary}
              createAndProcessDemoEvent={() => createAndProcessDemoEvent().catch((error) => setMessage(error.message))}
              openProposal={(id) => {
                setSelectedProposalId(id);
                setView("proposals");
              }}
            />
          )}
          {view === "proposals" && (
            <ProposalScreen
              proposals={proposals}
              selectedProposal={selectedProposal}
              selectedProposalId={selectedProposalId}
              setSelectedProposalId={setSelectedProposalId}
              review={(action) => review(action).catch((error) => setMessage(error.message))}
            />
          )}
          {view === "projects" && <ProjectsScreen projects={projects} />}
          {view === "goals" && <GoalsScreen targets={targets} />}
          {view === "documentation" && (
            <DocumentationScreen
              targets={targets}
              selectedTargetId={selectedTargetId}
              setSelectedTargetId={setSelectedTargetId}
              documents={documents}
              selectedDocumentId={selectedDocumentId}
              setSelectedDocumentId={setSelectedDocumentId}
              documentDetail={documentDetail}
              documentDraft={documentDraft}
              setDocumentDraft={setDocumentDraft}
              saveDocument={() => saveDocument().catch((error) => setMessage(error.message))}
              revisions={revisions}
            />
          )}
          {view === "settings" && <SettingsScreen workspaces={workspaces} targets={targets} />}
        </section>
      </div>
    </main>
  );
}

function Dashboard(props: {
  openProposals: number;
  acceptedProposals: number;
  targetCount: number;
  proposals: Proposal[];
  eventTitle: string;
  eventSummary: string;
  setEventTitle: (value: string) => void;
  setEventSummary: (value: string) => void;
  createAndProcessDemoEvent: () => void;
  openProposal: (id: string) => void;
}) {
  return (
    <div className="space-y-5">
      <section className="grid gap-5 border-b border-line pb-5 lg:grid-cols-[220px_1fr]">
        <div className="flex min-h-44 items-center justify-center rounded-lg bg-[var(--brand-surface)]">
          <img className="h-36 w-36 object-contain" src="/assets/ariadne-logo-light.png" alt="Ariadne logo" />
        </div>
        <div className="flex flex-col justify-center">
          <h2 className="text-5xl font-semibold leading-none tracking-normal">Ariadne</h2>
          <p className="mt-4 max-w-3xl leading-7 text-muted">
            Standalone review workspace for documentation updates after software changes.
          </p>
          <div className="mt-5 grid gap-3 md:grid-cols-3">
            <Metric label="Ready for review" value={props.openProposals} />
            <Metric label="Accepted" value={props.acceptedProposals} />
            <Metric label="Documentation targets" value={props.targetCount} />
          </div>
        </div>
      </section>
      <div className="grid gap-5 lg:grid-cols-[1fr_1.2fr]">
        <Card>
          <CardHeader>
            <CardTitle>Manual source event</CardTitle>
            <CardDescription>Create a demo change and let Ariadne prepare a proposal.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <Input value={props.eventTitle} onChange={(event) => props.setEventTitle(event.target.value)} />
            <Textarea value={props.eventSummary} onChange={(event) => props.setEventSummary(event.target.value)} />
            <Button onClick={props.createAndProcessDemoEvent}>Create proposal</Button>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Recent proposals</CardTitle>
            <CardDescription>Review-level documentation update suggestions.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-2">
            {props.proposals.slice(0, 5).map((proposal) => (
              <button
                key={proposal.id}
                className="w-full rounded-md border border-line bg-panel p-3 text-left transition hover:bg-panel-strong"
                onClick={() => props.openProposal(proposal.id)}
              >
                <div className="flex items-center justify-between gap-3">
                  <span className="font-semibold">{proposal.title}</span>
                  <Badge className={statusTone(proposal.status)}>{proposal.status}</Badge>
                </div>
                <p className="mt-1 text-sm text-muted">{proposal.summary}</p>
              </button>
            ))}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

function Metric({ label, value }: { label: string; value: number }) {
  return (
    <div className="rounded-lg border border-line bg-panel-strong p-4">
      <div className="text-2xl font-semibold">{value}</div>
      <div className="text-sm text-muted">{label}</div>
    </div>
  );
}

function ProposalScreen(props: {
  proposals: Proposal[];
  selectedProposal: Proposal | undefined;
  selectedProposalId: string;
  setSelectedProposalId: (id: string) => void;
  review: (action: "accept" | "reject") => void;
}) {
  const change = props.selectedProposal?.candidate_changes[0];
  return (
    <div className="grid gap-5 xl:grid-cols-[360px_1fr]">
      <Card>
        <CardHeader>
          <CardTitle>Proposals</CardTitle>
          <CardDescription>Drafts that are ready for human review.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-2">
          {props.proposals.map((proposal) => (
            <button
              key={proposal.id}
              className={cn(
                "w-full rounded-md border border-line p-3 text-left",
                props.selectedProposalId === proposal.id ? "bg-panel-strong" : "bg-panel"
              )}
              onClick={() => props.setSelectedProposalId(proposal.id)}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-sm font-semibold">{proposal.title}</span>
                <Badge className={statusTone(proposal.status)}>{proposal.status}</Badge>
              </div>
              <p className="mt-1 line-clamp-2 text-xs text-muted">{proposal.source_event?.title}</p>
            </button>
          ))}
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <CardTitle>{props.selectedProposal?.title ?? "No proposal selected"}</CardTitle>
              <CardDescription>{props.selectedProposal?.rationale}</CardDescription>
            </div>
            {props.selectedProposal && <Badge className={statusTone(props.selectedProposal.status)}>{props.selectedProposal.status}</Badge>}
          </div>
        </CardHeader>
        {props.selectedProposal && (
          <CardContent className="space-y-4">
            <p className="leading-7 text-muted">{props.selectedProposal.summary}</p>
            <div className="flex gap-2">
              <Button disabled={props.selectedProposal.status !== "ready_for_review"} onClick={() => props.review("accept")}>
                <Check className="h-4 w-4" />
                Accept
              </Button>
              <Button
                variant="outline"
                disabled={props.selectedProposal.status !== "ready_for_review"}
                onClick={() => props.review("reject")}
              >
                <X className="h-4 w-4" />
                Reject
              </Button>
            </div>
            {change && (
              <div className="grid gap-4 2xl:grid-cols-2">
                <ContentBlock title={`Original: ${change.document_path}`} content={change.original_content_snapshot} />
                <ContentBlock title="Candidate" content={change.candidate_content} />
                <div className="2xl:col-span-2">
                  <ContentBlock title="Diff" content={change.diff || "No diff available."} />
                </div>
              </div>
            )}
          </CardContent>
        )}
      </Card>
    </div>
  );
}

function ProjectsScreen({ projects }: { projects: Project[] }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Projects</CardTitle>
        <CardDescription>Configured origins for source events.</CardDescription>
      </CardHeader>
      <CardContent className="overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead className="text-muted">
            <tr className="border-b border-line">
              <th className="py-2">Name</th>
              <th>Slug</th>
              <th>Default branch</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            {projects.map((project) => (
              <tr key={project.id} className="border-b border-line/70">
                <td className="py-3 font-semibold">{project.name}</td>
                <td>{project.slug}</td>
                <td>{project.default_branch}</td>
                <td>{project.is_active ? "active" : "inactive"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </CardContent>
    </Card>
  );
}

function GoalsScreen({ targets }: { targets: DocumentationTarget[] }) {
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      {targets.map((target) => (
        <Card key={target.id}>
          <CardHeader>
            <CardTitle>{target.name}</CardTitle>
            <CardDescription>{target.type}</CardDescription>
          </CardHeader>
          <CardContent>
            <pre className="rounded-md border border-line bg-panel p-3 text-xs text-muted">
              {JSON.stringify(target.config, null, 2)}
            </pre>
          </CardContent>
        </Card>
      ))}
    </div>
  );
}

function DocumentationScreen(props: {
  targets: DocumentationTarget[];
  selectedTargetId: string;
  setSelectedTargetId: (id: string) => void;
  documents: DocumentSummary[];
  selectedDocumentId: string;
  setSelectedDocumentId: (id: string) => void;
  documentDetail: DocumentDetail | null;
  documentDraft: string;
  setDocumentDraft: (value: string) => void;
  saveDocument: () => void;
  revisions: DocumentRevision[];
}) {
  return (
    <div className="grid gap-5 xl:grid-cols-[320px_1fr]">
      <Card>
        <CardHeader>
          <CardTitle>Documentation</CardTitle>
          <CardDescription>Markdown target browser.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <select
            className="h-10 w-full rounded-md border border-line bg-panel px-3 text-sm"
            value={props.selectedTargetId}
            onChange={(event) => props.setSelectedTargetId(event.target.value)}
          >
            {props.targets.map((target) => (
              <option key={target.id} value={target.id}>
                {target.name}
              </option>
            ))}
          </select>
          <div className="space-y-2">
            {props.documents.map((document) => (
              <button
                key={document.document_external_id}
                className={cn(
                  "w-full rounded-md border border-line p-3 text-left text-sm",
                  props.selectedDocumentId === document.document_external_id ? "bg-panel-strong" : "bg-panel"
                )}
                onClick={() => props.setSelectedDocumentId(document.document_external_id)}
              >
                <span className="font-semibold">{document.document_title}</span>
                <span className="block text-xs text-muted">{document.document_path}</span>
              </button>
            ))}
          </div>
        </CardContent>
      </Card>
      <div className="space-y-5">
        <Card>
          <CardHeader>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <CardTitle>{props.documentDetail?.document_title ?? "Document"}</CardTitle>
                <CardDescription>{props.documentDetail?.version_identifier}</CardDescription>
              </div>
              <Button onClick={props.saveDocument}>Save manual edit</Button>
            </div>
          </CardHeader>
          <CardContent>
            <Textarea className="min-h-[460px]" value={props.documentDraft} onChange={(event) => props.setDocumentDraft(event.target.value)} />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Revision history</CardTitle>
            <CardDescription>Snapshots Ariadne created for this document.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-2">
            {props.revisions.map((revision) => (
              <div key={revision.id} className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-line bg-panel p-3">
                <span className="font-mono text-xs">{revision.version_identifier}</span>
                <Badge>{revision.change_type}</Badge>
                <span className="text-xs text-muted">{new Date(revision.created_at).toLocaleString()}</span>
              </div>
            ))}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

function SettingsScreen({ workspaces, targets }: { workspaces: Workspace[]; targets: DocumentationTarget[] }) {
  return (
    <div className="grid gap-5 lg:grid-cols-2">
      <Card>
        <CardHeader>
          <CardTitle>Workspace</CardTitle>
          <CardDescription>Demo workspace context.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          {workspaces.map((workspace) => (
            <div key={workspace.id} className="rounded-md border border-line bg-panel p-3">
              <div className="font-semibold">{workspace.name}</div>
              <div className="text-sm text-muted">{workspace.slug}</div>
              <p className="mt-2 text-sm text-muted">{workspace.description}</p>
            </div>
          ))}
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle>Connector readiness</CardTitle>
          <CardDescription>Configured documentation connectors.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          {targets.map((target) => (
            <div key={target.id} className="rounded-md border border-line bg-panel p-3">
              <div className="flex items-center justify-between">
                <span className="font-semibold">{target.name}</span>
                <Badge>{target.is_active ? "active" : "inactive"}</Badge>
              </div>
              <div className="mt-1 text-sm text-muted">{target.type}</div>
            </div>
          ))}
        </CardContent>
      </Card>
    </div>
  );
}

function ContentBlock({ title, content }: { title: string; content: string }) {
  return (
    <div>
      <div className="mb-2 text-sm font-semibold text-muted">{title}</div>
      <pre className="max-h-[520px] overflow-auto rounded-md border border-line bg-panel p-3 font-mono text-xs leading-5">{content}</pre>
    </div>
  );
}
