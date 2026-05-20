# Ariadne

Ariadne is a standalone service for guided maintenance of technical documentation after changes in a software project.

The current implementation is a compact demo slice:

- FastAPI backend
- PostgreSQL persistence through SQLAlchemy and Alembic
- React TypeScript frontend
- Tailwind and shadcn-style UI components
- workspace-based roles
- manual source events
- Markdown directory documentation connector
- deterministic `DummyLLM`
- proposal review with accept/reject
- document revision snapshots for accepted proposals and manual edits

External connectors such as GitHub, GitLab, Confluence, Jira, Notion, and real LLM providers are planned extensions. They are not implemented in this demo pass.

## Repository Structure

```text
backend/
  src/ariadne_doc_assistant/
    api/          FastAPI API routes
    connectors/   manual source and Markdown documentation connectors
    core/         proposal processing service
    llm/          deterministic DummyLLM
    storage/      SQLAlchemy base, session, ORM models
    templates/    backend landing fallback
    static/       original Ariadne CSS palette
  alembic/        database migration

frontend/
  src/
    components/ui/ shadcn-style primitives
    api.ts         API client
    App.tsx        Ariadne application screens

sample_docs/      local Markdown documentation target for the demo
assets/           Ariadne logo assets
```

## Backend Setup

From the repository root:

```bash
docker compose up postgres -d
cd backend
python -m venv .venv
./.venv/Scripts/python.exe -m pip install --upgrade pip
./.venv/Scripts/python.exe -m pip install -e .[dev]
./.venv/Scripts/alembic.exe upgrade head
./.venv/Scripts/uvicorn.exe ariadne_doc_assistant.main:app --reload --port 8000
```

OpenAPI is available at:

```text
http://localhost:8000/openapi
```

The API is served under:

```text
http://localhost:8000/api
```

## Frontend Setup

From the repository root:

```bash
cd frontend
npm install
npm run dev
```

The React app is available at:

```text
http://localhost:5173/
```

The Vite dev server proxies `/api` and `/assets` to the FastAPI backend on port `8000`.

## Demo Flow

1. Start PostgreSQL and the FastAPI backend.
2. Run the frontend dev server.
3. Open the Dashboard.
4. Create a manual source event.
5. Ariadne processes the event and creates a `ready_for_review` proposal.
6. Open the proposal detail.
7. Accept or reject the candidate documentation update.
8. If accepted, Ariadne writes the candidate content to `sample_docs/api.md` through the Markdown documentation connector.
9. Open Documentation to view or manually edit the Markdown document.
10. Revisions appear in the document history.

The backend seeds a demo user, workspace, project, manual source connection, Markdown documentation target, and workflow definition when API endpoints are first used.

## Configuration

Use `.env-template` as the local configuration template. Important variables:

- `APP_HOST`
- `APP_PORT`
- `APP_LOG_LEVEL`
- `POSTGRES_DATABASE_URL`
- `APP_OUTPUT_DIR`
- `APP_LLM_PROVIDER`

`APP_LLM_PROVIDER=dummy` is the current supported local behavior.

## Scope Notes

This implementation intentionally does not include production authentication, advanced permission management, vector search, real webhooks, real OpenAI integration, or complex proposal staleness detection.

Tests were intentionally left unchanged in this pass.
