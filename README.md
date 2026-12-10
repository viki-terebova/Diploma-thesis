# Ariadne

Ariadne keeps technical documentation up to date after changes in software. When a watched file in a Git repository changes, for example a configuration file or source code, Ariadne finds the documentation sections the change affects, uses a language model to propose new text for them, and routes the proposal to the team that owns the document. After the team accepts it, Ariadne writes the text into the documentation repository as one commit.

Ariadne is developed as part of a master's thesis.

## How it works

A change goes through ten steps. Steps 1–8 run without people, step 9 is the human review, and step 10 writes the approved text.

1. **Receive:** a trigger "repository R changed up to version X" is stored and answered with HTTP 202.
2. **Extract changes:** configuration files are compared key by key; every changed watched file also gets its diff and the changed blocks around it, independent of the language of the file.
3. **Mask sensitive values:** sensitive values are replaced by `***` before anything is stored or sent to the model.
4. **Resolve documentation:** search finds candidate sections; the model decides which are affected.
5. **Reserve and load** the affected sections, one proposal per document.
6. **Generate:** the model writes the new text of the sections.
7. **Check:** the program validates the answer of the model.
8. **Route** the proposal to the owner team of the document.
9. **Review:** the team edits the text, accepts, or rejects the proposal.
10. **Apply:** an accepted proposal is committed and pushed to the documentation repository.

The language model is used only in steps 4 and 6.

## Architecture

| Part | What it does | Technology |
|---|---|---|
| Frontend | The user interface, served by the backend | React, Vite, TanStack Query, Tailwind CSS, shadcn/ui |
| Backend | Receives triggers and serves the API under `/api` | Python 3.14, FastAPI |
| Worker | Runs the jobs of the workflow; the only part that accesses Git and the model | Python 3.14, same code base as the backend |
| Database | The state of triggers, changes, proposals, and jobs | PostgreSQL 16, SQLAlchemy 2, Alembic migrations inside the package |
| Clone storage | Local clones of the configuration and documentation repositories | A volume readable only by the worker |

The model is reached through an OpenAI-compatible interface. Identifiers are UUIDv7; the screens and API paths use readable codes such as `ARI-C000014` (a change) or `ARI-P000043` (a proposal).

The user interface has five screens: **Overview**, **Changes**, **Proposals**, **Jobs**, and **Models**. The API description is at <http://127.0.0.1:8000/api/docs> while Ariadne runs.

When `sign_in` is set in the configuration, a person signs in through an OpenID Connect provider before any screen. The provider gives the name, the teams, and the administrator role. The demo uses Keycloak.

## Running the demo

The demo runs Ariadne with Docker Compose on one computer, on invented repositories. You need Docker Desktop, Git, Python 3.14 or newer, and a model (a local OpenAI-compatible server, a free model of OpenRouter, or the fake model of the demo).

In short: create `.env` in the repository root (`.env` holds passwords and API keys and is never committed). Docker Compose does not start without these variables, and there are no default values:

| Variable | Content |
|---|---|
| `ARIADNE_DATABASE_PASSWORD` | The password of the PostgreSQL user `ariadne`. Keep it once the database volume exists. |
| `ARIADNE_OIDC_CLIENT_SECRET` | The client secret Ariadne uses at Keycloak |
| `ARIADNE_KEYCLOAK_ADMIN_PASSWORD` | The password of the Keycloak administrator |
| `ARIADNE_DEMO_USER_PASSWORD` | The password of the demo users `eva` and `adam` |

For the model, set `ARIADNE_MODEL_BASE_URL` and `ARIADNE_MODEL_API_KEY` (a local OpenAI-compatible server), or `ARIADNE_OPENROUTER_API_KEY`. Then

```powershell
docker compose up --build -d
$env:ARIADNE_DEMO_TOKEN = docker compose exec -T backend ariadne tokens create --source payment-config --name demo
python demo/demo.py init
python demo/demo.py change
```

and open <http://localhost:8000>. Sign in as `eva` (team `team-docs`) or `adam` (team `team-docs`, administrator) with the password from `ARIADNE_DEMO_USER_PASSWORD`. All steps, the scenarios, the choice of the model, and what to look for in the browser are in [demo/README.md](demo/README.md).

Docker Compose starts these services: `db` (PostgreSQL), `migrate` (runs once), `backend` (on `127.0.0.1:8000` only), `worker`, `keycloak` (the identity provider of the demo, on `127.0.0.1:8180` only), and, with `--profile fake-model`, `fake-model`.

## Command line

The backend and the worker run the same image with the command `ariadne`:

| Command | Effect |
|---|---|
| `ariadne migrate` | Bring the database to the latest schema |
| `ariadne serve [--host --port]` | Migrate, then run the backend (on 127.0.0.1 by default) |
| `ariadne work [--once]` | Run the worker; `--once` runs one job |
| `ariadne jobs requeue <code>` | Put a failed job back into the queue |
| `ariadne jobs cancel <code>` | Cancel a waiting or failed job |

The configuration file comes from `ARIADNE_CONFIG` or `--config`, the database connection from the `ARIADNE_DATABASE_*` variables. In the demo, for example:

```powershell
docker compose exec worker ariadne jobs requeue ARI-J000004
```

## Development

### Backend

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
python -m pip install -e .
```

`requirements.txt` and `requirements-dev.txt` hold the exact versions the tests passed with; the Docker image installs `requirements.txt`.

The tests need the PostgreSQL of Docker Compose on `127.0.0.1:55432`. They create and drop their own database `ariadne_test`; the demo database is not touched. From the repository root, with `.env` in place:

```powershell
docker compose up -d db
cd backend
python -m pytest
```

Set `ARIADNE_DATABASE_PASSWORD` in the shell that runs the tests, with the value from `.env`.

### Frontend

```powershell
cd frontend
npm install
npm run dev     # http://127.0.0.1:5173, forwards /api to the backend on port 8000
npm test        # vitest
npm run build
```

`npm run api-types` regenerates the TypeScript types of the API; it needs the Python of `backend/.venv` on the path.

## Repository layout

| Path | Content |
|---|---|
| `backend/` | The Python package `ariadne_doc_assistant`, its tests, and the Dockerfile |
| `frontend/` | The React user interface |
| `demo/` | The demo script, its configuration `ariadne.yaml`, and its instructions |
| `assets/` | The logo and the naming rules (`brand.md`) |
| `docker-compose.yml` | The services of the demo |

## Status

Steps 1–10 work for changes in Git repositories with Markdown documentation. In the review, a team can also answer the questions of the model, request a new version, and reject a proposal with a reason. Sign-in through OpenID Connect works. Notifications are not implemented.

## License

MIT, see [LICENSE](LICENSE).
