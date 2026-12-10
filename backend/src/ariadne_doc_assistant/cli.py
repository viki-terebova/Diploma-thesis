"""The command line `ariadne`.

    ariadne migrate                 bring the database to the latest schema
    ariadne serve [--host --port]   migrate, then run the backend (only on 127.0.0.1 by default)
    ariadne work [--once]           run the worker: one thread per lane; --once runs one job of any lane
    ariadne jobs requeue <code>     operator: put a failed job back into the queue
    ariadne jobs cancel <code>      operator: cancel a waiting or failed job
    ariadne tokens create ...       operator: a new trigger token of a source, printed once
    ariadne tokens list [--source]  operator: the trigger tokens, without the tokens themselves
    ariadne tokens revoke ...       operator: revoke a trigger token of a source by its name
    ariadne replay select ...       choose past commits of a replay source into a sample file (section 12.1)
    ariadne replay send <sample>    send the commits of a sample file to the trigger API; asks for the token

The database connection comes from the ARIADNE_DATABASE_* variables (storage/session.py), the configuration file from ARIADNE_CONFIG or
`--config` (default `ariadne.yaml`). Secrets come only from the environment (section 11).
"""

from __future__ import annotations

import argparse
import getpass
import json
import logging
import os
import sys
from pathlib import Path

import httpx

from ariadne_doc_assistant import trigger_tokens
from ariadne_doc_assistant.configuration import AriadneConfig, ConfigError, load_config
from ariadne_doc_assistant.connectors.git_documentation import GitDocumentationConnector
from ariadne_doc_assistant.connectors.git_source import GitSourceConnector
from ariadne_doc_assistant.jobs import queue
from ariadne_doc_assistant.jobs.queue import JobStateError
from ariadne_doc_assistant.jobs.runner import Runner, lanes, run_lanes
from ariadne_doc_assistant.storage.enums import JobType
from ariadne_doc_assistant.storage.session import database_url
from ariadne_doc_assistant.storage.sync import sync_configuration
from ariadne_doc_assistant.model import OpenAICompatibleAdapter
from ariadne_doc_assistant.replay import ReplayError, Sample, select_sample, send_sample
from ariadne_doc_assistant.workflow.prepare_proposal import prepare_proposal
from ariadne_doc_assistant.workflow.process_trigger import process_trigger
from ariadne_doc_assistant.workflow.regenerate import regenerate
from ariadne_doc_assistant.workflow.resolve_change import resolve_change, resolve_document
from ariadne_doc_assistant.workflow.write_proposal import write_proposal


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="ariadne")
    parser.add_argument("--config", default=os.environ.get("ARIADNE_CONFIG", "ariadne.yaml"))
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate")
    serve = commands.add_parser("serve")
    serve.add_argument("--host", default=os.environ.get("ARIADNE_HOST", "127.0.0.1"))
    serve.add_argument("--port", type=int, default=int(os.environ.get("ARIADNE_PORT", "8000")))
    work = commands.add_parser("work")
    work.add_argument("--once", action="store_true", help="run at most one job and stop")
    jobs = commands.add_parser("jobs")
    job_commands = jobs.add_subparsers(dest="job_command", required=True)
    for name in ("requeue", "cancel"):
        job_commands.add_parser(name).add_argument("job", help="the code of the job, e.g. ARI-J000007")
    tokens = commands.add_parser("tokens")
    token_commands = tokens.add_subparsers(dest="token_command", required=True)
    for name in ("create", "revoke"):
        command = token_commands.add_parser(name)
        command.add_argument("--source", required=True, help="the name of a source repository")
        command.add_argument("--name", required=True, help="who or what uses the token, e.g. ci")
    token_commands.add_parser("list").add_argument("--source", help="only the tokens of this source")
    replay = commands.add_parser("replay")
    replay_commands = replay.add_subparsers(dest="replay_command", required=True)
    choose = replay_commands.add_parser("select")
    choose.add_argument("--source", required=True, help="the name of a replay source")
    choose.add_argument("--size", type=int, default=40)
    choose.add_argument("--seed", type=int, required=True)
    choose.add_argument("--since", help="only commits from this day on (YYYY-MM-DD, UTC)")
    choose.add_argument("--out", type=Path, required=True, help="the sample file")
    choose.add_argument("--strata", type=Path, required=True, help="the strata file, kept from the annotator")
    send = replay_commands.add_parser("send")
    send.add_argument("sample", type=Path)
    send.add_argument("--url", default="http://127.0.0.1:8000", help="the address of the Ariadne backend")
    return parser.parse_args(argv)


def _session_factory():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    return sessionmaker(bind=create_engine(database_url(), pool_pre_ping=True), expire_on_commit=False)


def handlers(config: AriadneConfig) -> dict:
    """The handlers of the job types implemented so far; jobs of other types fail with a reason."""

    sources = GitSourceConnector(config.clones_dir)
    docs = GitDocumentationConnector(config.clones_dir)

    def resolve(session, payload, cfg):
        model = OpenAICompatibleAdapter.from_environment(cfg.model_for("select_sections"), os.environ)
        if "document_path" in payload:  # step 4 for a document named by a reviewer
            resolve_document(session, payload, cfg, docs, model)
        else:
            resolve_change(session, queue.reference(payload, "change_event_id"), cfg, sources, docs, model)

    def prepare(session, payload, cfg):
        model = OpenAICompatibleAdapter.from_environment(cfg.model_for("generate", payload.get("model")), os.environ)
        prepare_proposal(session, payload, cfg, sources, docs, model)

    def regen(session, payload, cfg):
        model = OpenAICompatibleAdapter.from_environment(cfg.model_for("generate", payload.get("model")), os.environ)
        regenerate(session, payload, cfg, sources, docs, model)

    return {
        JobType.PROCESS_TRIGGER: lambda session, payload, cfg: process_trigger(
            session, queue.reference(payload, "trigger_id"), cfg, sources
        ),
        JobType.RESOLVE_CHANGE: resolve,
        JobType.PREPARE_PROPOSAL: prepare,
        JobType.PROCESS_AGAIN: prepare,
        JobType.REGENERATE: regen,
        JobType.WRITE_PROPOSAL: lambda session, payload, cfg: write_proposal(session, payload, cfg, docs),
    }


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    logging.basicConfig(level=os.environ.get("ARIADNE_LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        if args.command == "migrate":
            from ariadne_doc_assistant.migrate import upgrade

            upgrade(database_url())
            return 0
        if args.command == "jobs":
            factory = _session_factory()
            with factory.begin() as session:
                job_id = queue.job_with_code(session, args.job)
                if args.job_command == "requeue":
                    queue.requeue(session, job_id)
                else:
                    queue.cancel(session, job_id)
            print(f"job {args.job}: {args.job_command} done")
            return 0
        config = load_config(Path(args.config))
        if args.command == "tokens":
            return _tokens(args, config)
        if args.command == "replay":
            return _replay(args, config)
        if args.command == "serve":
            import uvicorn

            from ariadne_doc_assistant.api.app import create_app
            from ariadne_doc_assistant.migrate import upgrade

            upgrade(database_url())
            uvicorn.run(create_app(config, _session_factory()), host=args.host, port=args.port)
            return 0
        if args.once:
            Runner(_session_factory(), config, handlers(config)).run_once()
        else:  # pragma: no cover - runs until the process is stopped
            run_lanes(lanes(_session_factory(), config, handlers(config)))
        return 0
    except (ConfigError, JobStateError, ReplayError, trigger_tokens.TokenError, RuntimeError) as error:
        print(f"ariadne: {error}", file=sys.stderr)
        return 1


def _replay(args: argparse.Namespace, config: AriadneConfig) -> int:
    if args.replay_command == "select":
        sample, strata = select_sample(config, args.source, args.size, args.seed, args.since)
        args.out.write_text(sample.to_json(), encoding="utf-8")
        args.strata.write_text(json.dumps(strata, indent=2) + "\n", encoding="utf-8")
        print(f"{len(sample.commits)} commits chosen from {sum(sample.eligible.values())} eligible")
        return 0
    sample = Sample.from_json(args.sample.read_text(encoding="utf-8"))
    source = config.source(sample.source)
    if source is None or not source.replay:
        raise ReplayError(f"{sample.source} is not a configured replay source")
    token = getpass.getpass(f"Token of {source.name}: ")
    if not token:
        raise ReplayError(f"no token of {source.name} was given; create one with `ariadne tokens create`")
    with httpx.Client(base_url=args.url) as client:
        for code in send_sample(sample, client, token):
            print(code)
    return 0


def _tokens(args: argparse.Namespace, config: AriadneConfig) -> int:
    with _session_factory().begin() as session:
        if args.token_command == "create":
            sync_configuration(session, config)
            token = trigger_tokens.create(session, args.source, args.name)
        elif args.token_command == "revoke":
            trigger_tokens.revoke(session, args.source, args.name)
        else:
            rows = trigger_tokens.list_tokens(session, args.source)
    if args.token_command == "create":
        print(token)
        print(f"the token {args.name} of {args.source}; it is shown only now", file=sys.stderr)
    elif args.token_command == "revoke":
        print(f"the token {args.name} of {args.source} is revoked")
    else:
        for row in rows:
            state = f"revoked {row.revoked_at:%Y-%m-%d %H:%M}" if row.revoked_at else "active"
            used = f"{row.last_used_at:%Y-%m-%d %H:%M}" if row.last_used_at else "never"
            print(f"{row.source}  {row.name}  created {row.created_at:%Y-%m-%d %H:%M}  last used {used}  {state}")
    return 0


def run() -> None:  # pragma: no cover - the console script
    sys.exit(main())
