# Local demo: steps 1–10

Shows what the core does so far:

1. A change of configuration or code in a Git repository is received.
2. A configuration file is compared key by key. Every changed file also gets its diff, its changed functions, and the uses of the changed names in other files. Everything is masked and stored.
3. The model chooses which sections of the documentation the change affects.
4. For each affected document, the model writes the new text of the affected sections, the program checks it, and the proposal is routed to its owner team.
5. The team reviews the proposal: it can edit the text of a section, accept it, or reject it (step 9).
6. An accepted proposal is written into the documentation repository as one commit by Ariadne (step 10).

All names and values are invented.

Requirements:

- Docker Desktop running;
- Git;
- Python 3.14 or newer on the host;
- a model: a server with an OpenAI-compatible interface in the local network (e.g. LM Studio), a free model of OpenRouter, or the fake model (see *Choosing the model*).

## Steps

The commands below are for PowerShell. Run every step in the same shell.

1. Create `.env` in the repository root with the four required passwords (see *Running the demo* in the main README) and the address and key of your model (see *Choosing the model*). `docker compose` reads `.env`; it is never committed.

2. Start Ariadne. This starts the backend and the user interface on 127.0.0.1:8000, the worker, the database, and Keycloak on 127.0.0.1:8180:

   ```powershell
   docker compose up --build -d
   ```

   Keycloak imports the realm `ariadne` from `demo/keycloak/ariadne-realm.json`. The realm has two invented users, both in the team `team-docs`: `eva` and `adam`, who is also an administrator. Their password is the value of `ARIADNE_DEMO_USER_PASSWORD` in `.env`. The browser reaches Keycloak at `keycloak.localhost:8180`, so nothing else on this computer may listen on port 8180, also not on `::1`.

3. Create a trigger token of the demo source and keep it in the shell. Ariadne prints it only once and stores only its hash. `demo.py` reads it from `ARIADNE_DEMO_TOKEN`; without it, the script asks for the token:

   ```powershell
   $env:ARIADNE_DEMO_TOKEN = docker compose exec -T backend ariadne tokens create --source payment-config --name demo
   ```

   In a new shell, the token is not there any more. Either paste it when `demo.py` asks, or revoke it and create a new one: `docker compose exec -T backend ariadne tokens revoke --source payment-config --name demo`. `ariadne tokens list` shows the tokens, never the tokens themselves.

4. Create the configuration and documentation repositories. The first trigger only records the starting version:

   ```powershell
   python demo/demo.py init
   ```

5. Change the configuration and send a trigger:

   ```powershell
   python demo/demo.py change
   ```

6. Optional: break the catalog. The trigger fails and nothing is stored:

   ```powershell
   python demo/demo.py broken
   ```

### More scenarios

Each command commits one change of `config/payment.yaml` and sends a trigger. They can run in any order, each once, except `again`, `password`, `leaked-secret`, and `edit-docs`, which can run any number of times. Run them one after another and let the worker finish in between: changes of one source are processed in order.

The scenarios need the documentation, configuration, and code that `init` creates. If `demo/repos` was created before 2026-11-25, start again first (see *Starting again*).

| Command | Change | Expected result | Fake model |
|---|---|---|---|
| `change` | `timeout_seconds` 30 → 60. New key `max_retries`. New database host. Two rotated secrets. | The secrets show as `***`. One proposal for each document: payments, FAQ, operations. | Replaces 30 and `db1.internal`. |
| `again` | `timeout_seconds` +30. You can run it many times. | The new proposal supersedes the open proposal of the same section. It holds both changes, e.g. 30 → 90. | Replaces both values in order. |
| `support-email` | `support.email` → `support@shop.example`. | Three proposals: payments, shipping, FAQ. They are prepared in parallel jobs. | Replaces the address in all three. |
| `refunds` | `refund_window_hours: 48` → `refund_window_days: 14`. | The rename is one removed key and one added key. The text must change the number and the unit. | Finds the section. Does not change it. |
| `apple-pay` | New key `apple_pay_enabled: true`. | No section mentions it. The catalog links the key to `payments.md`. Ariadne proposes a new section. | Proposes the section *Changed settings*. |
| `cash` | `cash_on_delivery` removed. | The documentation must remove the option. The FAQ does not name the key. The search must find it by its words. | Finds the section. Does not change it. |
| `countries` | `[SK, CZ]` → `[SK, CZ, AT, HU]`. | The text must name two more countries. | Finds the section. Does not change it. |
| `max-amount` | `max_amount_eur` 5000 → 10000. | The value changes in a Markdown table. | Replaces 5000 in the table. |
| `installments` | New key `installments_enabled: true`. | No section mentions it. The catalog has no entry for it. The change should end as a *documentation gap*. A person must write the text. | Not tried. |
| `password` | `database.password` rotated. Nothing else. You can run it many times. | The key change shows `*** -> ***`. The model should find nothing to document. | Not tried. |
| `leaked-secret` | A password is written into the section *Database connection*. Then the database host changes. You can run it many times. | If step 4 chooses the section, Ariadne leaves it out. The document is left *by hand*. The reason is shown. | Not tried. |
| `edit-docs` | A writer edits the section *Payment time limit*. You can run it many times. | An older proposal of that section becomes *outdated* on Accept. Nothing is written. *Process again* prepares a new proposal. | No model for the edit. *Process again* uses the model. |

The fake model only replaces values, so for `refunds`, `cash`, and `countries` it shows what Ariadne finds, not what a good text would be.

### Code scenarios

Each command commits one change of `src/payment/retry.py` and sends a trigger. The section *Failed payments* of `payments.md` describes what this code does. Each command runs once.

| Command | Change | Expected result |
|---|---|---|
| `retry-delay` | `retry_delay` returns `5 * attempt` instead of `2 * attempt`. | The search finds *Failed payments* by the word *attempt*. The text must say 5 and 10 seconds instead of 2 and 4. |
| `declined-cards` | `should_retry` no longer excludes `card_declined`. | The text must drop the sentence that a declined card is not tried again. |
| `refactor` | The parameter `attempt` of `should_retry` is renamed. The behavior stays. | The search finds *Failed payments*. The model should decide that nothing changes: no documentation change is needed. |

The fake model is not tried with code scenarios.

To show the triggers and the latest change again:

```powershell
python demo/demo.py show
```

With sign-in on, the API answers only a signed-in person, so `show` only points to the browser. Triggers still work: they use the trigger token.

## In the browser

Open <http://localhost:8000>, not 127.0.0.1: the sign-in returns to the address `redirect_uri` of `demo/ariadne.yaml`. Select **Sign in** and sign in as `eva` or `adam`. The side bar leads to the overview, changes, proposals, jobs, and models. At its end, it shows the name, the teams, the administrator mark, and **Sign out**.

**Overview**: four numbers on top, then every trigger, change, and proposal is a row in one of three lists:
- *Needs you*: first what failed or is left to a person, then the proposals to review;
- *In progress*: received triggers, changes being analysed, proposals being written;
- *Done in the last 7 days*: folded; below it, links to older changes and closed proposals.

In *Needs you*:
- a row marked *Failed* can succeed with another attempt;
- a row marked *By hand* is left to a person on purpose, e.g. a documentation gap or a section that looks like it contains a secret.

The page reloads by itself while something runs. The model can take a minute.

**The detail of a change** shows the line of the workflow: steps 1–4, then one row per affected document with steps 5–10 and its proposal. Below the current step it says what happens now, e.g. the attempt. The tabs below the line hold the details. What to look for after step 4:

- **Key changes:**
  - `payment.timeout_seconds 30 -> 60` with its comment;
  - the added `payment.max_retries`;
  - `database.password *** -> ***` and `payment.merchant_id *** -> ***`: the change is visible, the values are not.
- **Sections:** the sections found in `customer-docs` and the decision of the model with its reason. *Payment time limit* states 30 seconds and should be affected. *Database connection* names the old host and should be affected as well.
- **The rows of the documents:** steps 5–8 are done, step 9 waits for the review by `team-docs`, the default team, because the demo documentation has no catalog. Step 10 starts after the acceptance.
- **Jobs:** every job of the change with its step; the requests to the model are collapsed under the table, with the answers and the tokens.
- **Trigger:** the triggers and the commits.

Commits, files, and documents are shown as text, not as links. The demo repositories are local folders without a web interface, so `demo/ariadne.yaml` has no link patterns. With a Git server, set `commit_url`, `file_url`, and `compare_url` for a source and `commit_url` and `file_url` for a documentation target.

If the model server cannot be reached, step 4 is shown as *retrying after an error* with the attempt. After the last attempt it is shown as failed with the reason, and the change is in *Needs you* on the overview. When the model server answers again, click *Retry* on its row, or in the header of the detail of the change: step 4 runs again on the stored change, and the change moves to *In progress*. A failed trigger, a document that could not be prepared, and a proposal that could not be written have the same *Retry* on their row. Rows marked *By hand* have none: they need a person, not another attempt.

The API description is at <http://127.0.0.1:8000/api/docs>.

### Review and write (steps 9 and 10)

Open *Proposals* in the side bar, or a proposal in *Needs you*. The list shows the proposals of the chosen team; the buttons of the states show how many there are. The detail of a proposal shows the line of its change with its own row highlighted, and the tabs *Sections*, *History*, and *Jobs*. The actions are at the top and stay visible:

- **Edit** changes the Markdown source of a section. A text with a secret or a link with a disallowed scheme is refused with the line.
- **Accept** asks for a confirmation and creates the job that writes the proposal.
- **Reject** closes the proposal with the reason *no documentation needed* and an optional comment.
- **Retry** and **Cancel** appear when writing failed (*Write failed*) or the proposal could not be prepared. *Retry* tries again; *Cancel* asks for a confirmation and closes the proposal as rejected with the reason *could not be written* or *could not be prepared*.

After the acceptance, the worker writes the proposal into `demo/repos/customer-docs` as one commit by `Ariadne <ariadne@invalid>`, with the trailer `Ariadne-Proposal: <code> v<n>`. To see it:

```powershell
git -C demo/repos/customer-docs log -1
```

The demo documentation repository has a checked-out branch, so `demo.py init` lets a push update its files (`receive.denyCurrentBranch updateInstead`). For repositories created before this, run the same once:

```powershell
git -C demo/repos/customer-docs config receive.denyCurrentBranch updateInstead
```

If someone edited a section in the repository since the proposal was prepared, the proposal becomes *outdated* and nothing is written. Its detail then has **Process again**: steps 5–8 run again for its document, from the current text, and a new proposal with the same sections and changes is prepared for review. The outdated proposal stays closed and links the new one (*Processed again as*); in the overview it moves from *Needs you* to *Done*.

**Wrong place** is a reason of *Reject*: the reviewer names the right document. The API accepts it as well. The document must be in the index of a configured target, e.g. with the code of a proposal to review and its revision:

```powershell
$body = '{"revision": 1, "reason": "wrong_place", "place": "customer-docs:customer-guide/shipping.md", "comment": "It belongs to the shipping guide."}'
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/proposals/ARI-P000001/reject -ContentType application/json -Body $body
```

The proposal is closed as rejected for the wrong place, and step 4 runs again for its change, only in the named document. Its sections are marked *In the document the reviewer named*. If the model finds nothing to change there and no gap, the document is left *by hand* with the reason of the model.

## Choosing the model

`demo/ariadne.yaml` lists the three models the demo may use. Each has its own variables in `.env`:

| Model | Variables in `.env` | Notes |
|---|---|---|
| `qwen/qwen3.8-27b` on a server in the local network, e.g. LM Studio | `ARIADNE_MODEL_BASE_URL`, `ARIADNE_MODEL_API_KEY` | Change the name in `demo/ariadne.yaml` to the model your server serves. |
| A free model of OpenRouter | `ARIADNE_OPENROUTER_API_KEY` (`ARIADNE_OPENROUTER_BASE_URL` defaults to `https://openrouter.ai/api/v1`) | Put the id of the model, ending with `:free`, in `demo/ariadne.yaml`. It must support structured outputs: <https://openrouter.ai/models?supported_parameters=structured_outputs>. One key works for every model. |
| `demo-fake`, the fake model | none | Start it with `docker compose --profile fake-model up -d`. |

The model that is used is the one with `default_for: [select_sections, generate]` in `demo/ariadne.yaml`. To switch, move that line to another model and restart the worker:

```powershell
docker compose up -d --force-recreate worker
```

Free models of OpenRouter allow 50 requests a day without bought credits (20 per minute). Each scenario takes one request for step 4 and one per affected document, plus a retry for each answer that fails validation.

### The fake model

When no model server is available, a fake model can replace it. It is not a language model. It answers by fixed rules:
- **step 4:** a section that contains an old value or the name of a changed key is affected;
- **step 6:** the old values are replaced by the new ones, and each new value is marked for checking.

Every request shows the model `demo-fake`, and every reason it writes starts with "Demo fake model:". Its texts say nothing about the quality of a real model.

Move `default_for: [select_sections, generate]` to `demo-fake` and start it with the worker:

```powershell
docker compose --profile fake-model up --build -d
```

Changes processed afterwards use the fake model. To repeat a step that failed because the model server was not reachable, click *Retry* on its row in *Needs you* or on the detail of the change. Instead, the operator can put the failed job back into the queue with a command. The code of the job (e.g. `ARI-J000004`) is shown on the detail of the change:

```powershell
docker compose exec worker ariadne jobs requeue ARI-J000004
```

To return to a real model, move the line back.

## Screenshots and videos

`demo/screenshots.py` runs nine representative scenarios and reviews their proposals in a visible Chromium browser. It needs a real model; the fake model does not support code scenarios.

1. Install Playwright, its browser, and ffmpeg once (about 180 MB):

   ```powershell
   pip install -r demo/requirements.txt
   python -m playwright install chromium
   ```

2. Run the script from the root of the repository:

   ```powershell
   python demo/screenshots.py
   ```

   The script first deletes all data of Ariadne and `demo/repos` (see *Starting again*), so it asks before it starts. `--yes` skips the question. It starts Ariadne, creates a new trigger token itself, never prints it, and runs `init`. When sign-in is on, it signs in as the demo person `eva` (password from `ARIADNE_DEMO_USER_PASSWORD`). Eva is in the team `team-a`, which owns the proposals of the demo catalog, so she can decide them.

   Without arguments, it runs the scenarios of the table below, in this order. Other scenarios of *More scenarios* and *Code scenarios* can be given as arguments. `broken` must be the last one.

What the browser does:

| Scenario | Actions |
|---|---|
| `change` | **Accept** of each proposal. |
| `refunds` | **Accept**. |
| `cash` | **Accept**. |
| `apple-pay` | **Accept**. |
| `leaked-secret` | Nothing: the change and its proposals are shown. The document with the password is left *by hand*. |
| `retry-delay` | **Accept**. |
| `declined-cards` | **Wrong text** with the comment "The new rule is at the end and is easy to miss. Start with it: declined cards are now retried too. Then give the retry times.", then **Accept** of the new version. |
| `refactor` | Nothing: no documentation change is expected. A proposal, if there is one, is rejected as *No documentation needed*. |
| `broken` | Nothing: the overview shows the failed trigger. No change is stored. |

When the model asks questions, the script answers each of them with a fixed text of the scenario, written in `ANSWERS` in the script. The answers state only facts of the demo data.

The results go to `demo/screenshots/<date-time>/<scenario>/`, a new folder for each run and a subfolder for each scenario:
- `demo.mp4`: one video of the scenario. The browser moves only by clicks, as a person would. A cursor moves smoothly to each place before a click, the page scrolls smoothly, and each text is typed. While Ariadne works, a label at the bottom says what is waited for, from the job that runs, e.g. "Waiting for the model: writing the proposal for customer-guide/payments.md…". The wait itself is cut out of the video. After it, a second label says how long the wait took and how long each step took, e.g. "Done in 7 min 32 s · reading the commit 3 s · affected sections 1 min 10 s · 2 proposals 6 min 22 s". If ffmpeg fails, the video is the raw recording `demo.webm`, with the whole wait;
- `NN-<what>.png`: full-page screenshots of the change (tabs *Changes* and *Sections*), of each proposal (tab *Sections*), and of each step of the review. A second browser page without video takes them, so the screenshots show no cursor and do not disturb the video.

The script waits for Ariadne at most 30 minutes per step. If a step does not finish or fails, the script prints a warning, takes the screenshots of the state as it is, and continues. With a local model, the whole run can take several hours; the computer must not go to sleep.

The test `backend/tests/test_demo_screenshots.py` runs the script and checks the results through the API. It deletes the data as well, so it runs only with `ARIADNE_DEMO_E2E=1`.

## Starting again

Run `docker compose down -v`, which removes the database (with the trigger tokens) and the clones, and delete `demo/repos`. Then create a new token as in step 3. `demo/repos` is generated by the demo and is not meant to be committed.

A database with numeric identifiers (migrations 0001-0005) cannot be migrated to the new schema; start again as above.

## The user interface without Docker

```powershell
cd frontend
npm install
npm run dev
```

This serves the interface on <http://127.0.0.1:5173> and forwards `/api` to the backend on port 8000. To regenerate the types of the API, run `npm run api-types` with the Python of `backend/.venv` on the path.
