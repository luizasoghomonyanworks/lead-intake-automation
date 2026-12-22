"""Command line interface. Creates the real objects and wires them together."""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import logging
import os
import sys
from collections import Counter
from pathlib import Path

import httpx
import uvicorn
from dotenv import load_dotenv
from pydantic import ValidationError

from .api import create_app
from .config import ConfigError, Settings, load_settings
from .extraction import ClaudeExtractor, Extractor, FakeExtractor, make_client
from .intake import IntakeService
from .limiter import RateLimiter
from .models import LeadIn, Status
from .notifier import ConsoleNotifier, Notifier, TelegramNotifier
from .pipeline import Pipeline
from .privacy import setup_logging
from .sheets import CsvSheetWriter, GoogleSheetWriter, SheetWriter, open_google_worksheet
from .storage import Storage, make_dedup_key

log = logging.getLogger("lead_intake")

EXAMPLES = Path("examples/leads.jsonl")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    setup_logging()
    load_dotenv(Path(".env"))
    try:
        settings = load_settings(os.environ)
        return args.command(args, settings)
    except ConfigError as error:
        print(f"Configuration error: {error}", file=sys.stderr)
        return 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lead_intake")
    commands = parser.add_subparsers(required=True, metavar="command")

    dry_run = argparse.ArgumentParser(add_help=False)
    dry_run.add_argument("--dry-run", action="store_true", help="print the notifications")
    offline = argparse.ArgumentParser(add_help=False, parents=[dry_run])
    offline.add_argument("--fake-llm", action="store_true", help="simple rules instead of Claude")

    serve = commands.add_parser("serve", parents=[offline], help="start the web server")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.set_defaults(command=cmd_serve)

    process = commands.add_parser("process-file", parents=[offline], help="process a JSONL file")
    process.add_argument("path", type=Path)
    process.set_defaults(command=cmd_process_file)

    retry = commands.add_parser("retry-failed", parents=[offline], help="process failed leads")
    retry.set_defaults(command=cmd_retry_failed)

    samples = commands.add_parser("send-samples", help="send the examples to a running server")
    samples.add_argument("--url", default="http://localhost:8000")
    samples.set_defaults(command=cmd_send_samples)

    show = commands.add_parser("show", help="show one lead from the database")
    show.add_argument("lead_id")
    show.set_defaults(command=cmd_show)
    return parser


def make_pipeline(args: argparse.Namespace, settings: Settings, storage: Storage) -> Pipeline:
    extractor: Extractor
    if args.fake_llm:
        extractor = FakeExtractor()
    elif settings.anthropic_api_key:
        extractor = ClaudeExtractor(make_client(settings.anthropic_api_key), settings.model)
    else:
        raise ConfigError("Set ANTHROPIC_API_KEY in .env, or use --fake-llm")

    sheet: SheetWriter
    account_file = settings.google_service_account_file
    if settings.sheet_backend == "google" and account_file:
        sheet = GoogleSheetWriter(
            lambda: open_google_worksheet(
                account_file, settings.google_sheet_id, settings.google_sheet_tab
            )
        )
    else:
        sheet = CsvSheetWriter(settings.csv_path)

    notifier: Notifier | None = None
    if args.dry_run:
        notifier = ConsoleNotifier()
    elif settings.telegram_token:
        notifier = TelegramNotifier(settings.telegram_token, settings.telegram_chat_id)

    return Pipeline(
        storage,
        extractor,
        sheet,
        notifier,
        hot_budget=settings.hot_budget,
        retry_delay=settings.retry_delay_seconds,
        sheet_url=settings.sheet_url,
    )


def cmd_serve(args: argparse.Namespace, settings: Settings) -> int:
    storage = Storage(settings.db_path)
    try:
        service = IntakeService(storage, make_pipeline(args, settings, storage))
        limiter = RateLimiter(settings.rate_limit_per_minute, window_seconds=60)
        app = create_app(service, limiter, settings.webhook_secret)
        # log_config=None sends uvicorn's messages through our masking formatter.
        uvicorn.run(app, host=args.host, port=args.port, log_config=None, access_log=False)
    finally:
        storage.close()
    return 0


def cmd_process_file(args: argparse.Namespace, settings: Settings) -> int:
    leads = read_leads(args.path)
    storage = Storage(settings.db_path)
    try:
        pipeline = make_pipeline(args, settings, storage)
        lead_ids = []
        for data in leads:
            key = make_dedup_key(data, "file")
            if args.fake_llm:
                key = f"fake:{key}"  # an offline try must not block a later run with Claude
            lead, is_new = storage.add(data, data.source or "file", key)
            # An unfinished lead is left from a run of this command that was interrupted.
            if is_new or lead.status in (Status.RECEIVED, Status.PROCESSING):
                lead_ids.append(lead.id)
            else:
                print(f"{lead.id}: already received today ({lead.status}), skipped")
        return asyncio.run(process_all(pipeline, lead_ids))
    finally:
        storage.close()


def cmd_retry_failed(args: argparse.Namespace, settings: Settings) -> int:
    storage = Storage(settings.db_path)
    try:
        pipeline = make_pipeline(args, settings, storage)
        return asyncio.run(process_all(pipeline, storage.ids_with_status(Status.FAILED)))
    finally:
        storage.close()


async def process_all(pipeline: Pipeline, lead_ids: list[str]) -> int:
    counts = Counter([await pipeline.process(lead_id) for lead_id in lead_ids])
    summary = ", ".join(f"{count} {status}" for status, count in counts.items())
    print(f"Processed {len(lead_ids)} leads{': ' if summary else ''}{summary}")
    return 1 if counts[Status.FAILED] else 0


def cmd_send_samples(args: argparse.Namespace, settings: Settings) -> int:
    url = f"{args.url.rstrip('/')}/api/leads"
    with httpx.Client(timeout=10.0) as client:
        for data in read_leads(EXAMPLES):
            try:
                response = client.post(url, json=data.model_dump() | {"source": "sample"})
            except httpx.HTTPError as error:
                print(f"{args.url} does not answer: {type(error).__name__}", file=sys.stderr)
                return 1
            print(response.status_code, response.text)
    return 0


def cmd_show(args: argparse.Namespace, settings: Settings) -> int:
    storage = Storage(settings.db_path)
    try:
        lead = storage.get(args.lead_id)
    finally:
        storage.close()
    if lead is None:
        print(f"No lead {args.lead_id}", file=sys.stderr)
        return 1
    extraction = lead.extraction.model_dump() if lead.extraction else None
    record = dataclasses.asdict(lead) | {"extraction": extraction}
    print(json.dumps(record, indent=2, ensure_ascii=False, default=str))
    return 0


def read_leads(path: Path) -> list[LeadIn]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as error:
        raise ConfigError(f"Cannot read {path}: {type(error).__name__}") from None
    leads = []
    for number, line in enumerate(lines, start=1):
        if line.strip():
            try:
                leads.append(LeadIn.model_validate_json(line))
            except ValidationError:
                raise ConfigError(f"{path}, line {number}: not a valid lead") from None
    return leads


if __name__ == "__main__":
    sys.exit(main())
