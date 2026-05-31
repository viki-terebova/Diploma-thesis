# Ariadne

Ariadne is a connector-oriented system for guided maintenance of technical documentation after software changes.

This repository currently contains a deliberately small local demo. The goal is not to implement the full final system yet, but to show the core idea end to end:

1. A source event describes a software change.
2. Ariadne creates a documentation update proposal.
3. A reviewer accepts or rejects the proposal.
4. If accepted, Ariadne writes the proposed change to a local Markdown document.
5. Ariadne stores a simple document revision record.

## Current Scope

Implemented:

- FastAPI backend.
- PostgreSQL persistence through SQLAlchemy and Alembic.
- Minimal database model:
  - workspace
  - project
  - documentation target
  - source event
  - proposal
  - document revision
- One local Markdown documentation connector.
- One simple deterministic workflow using `sample_docs/`.
- Small API surface for the demo workflow.
- Existing landing page and OpenAPI docs.

Not implemented yet:

- React frontend.
- shadcn/ui.
- Production authentication and permissions.
- Real GitHub/GitLab/Confluence integrations.
- Real OpenAI integration.
- Advanced search, embeddings, background jobs, or proposal staleness detection.

## Run Locally

From the repository root in PowerShell:

```powershell
docker compose up postgres -d
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
python -m alembic upgrade head
python -m uvicorn ariadne_doc_assistant.main:app --reload --port 8000
```

From Git Bash or a Unix shell:

```bash
docker compose up postgres -d
cd backend
python -m venv .venv
source .venv/Scripts/activate
python -m pip install --upgrade pip
python -m pip install -e .[dev]
python -m alembic upgrade head
python -m uvicorn ariadne_doc_assistant.main:app --reload --port 8000
```

Open:

- landing page: `http://localhost:8000/`
- OpenAPI docs: `http://localhost:8000/openapi`

## Demo API Flow

Seed the demo workspace/project/documentation target:

```bash
curl -X POST http://localhost:8000/demo/seed
```

Create a source event:

```bash
curl -X POST http://localhost:8000/source-events \
  -H "Content-Type: application/json" \
  -d '{
    "title": "API configuration changed",
    "summary": "The timeout configuration behavior changed and the API documentation should mention it."
  }'
```

Process the source event using the returned event id:

```bash
curl -X POST http://localhost:8000/source-events/<source-event-id>/process
```

Inspect proposals:

```bash
curl http://localhost:8000/proposals
```

Accept a proposal:

```bash
curl -X POST http://localhost:8000/proposals/<proposal-id>/accept
```

The accepted content is written to `sample_docs/api.md`, and a revision is available at:

```bash
curl http://localhost:8000/document-revisions
```

Rejecting a proposal does not change the Markdown document:

```bash
curl -X POST http://localhost:8000/proposals/<proposal-id>/reject
```

## Notes

This is intentionally the smallest useful version of Ariadne. It keeps the architecture understandable and leaves room for later connector, frontend, and permission work without making the presentation demo heavier than necessary.
