import csv
import json
from pathlib import Path

import pytest

from lead_intake import __main__ as cli
from lead_intake.config import ConfigError, load_settings
from lead_intake.models import Status
from lead_intake.storage import Storage

EXAMPLES = Path(__file__).parent.parent / "examples" / "leads.jsonl"
OFFLINE = ["--fake-llm", "--dry-run"]
VARIABLES = ["ANTHROPIC_API_KEY", "SHEET_BACKEND", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"]


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    """Every test runs in an empty folder, without the settings of the developer."""
    for name in [*VARIABLES, "DB_PATH", "CSV_PATH", "HOT_BUDGET"]:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def table():
    with open("data/leads.csv", encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def test_process_file(capsys):
    assert cli.main(["process-file", str(EXAMPLES), *OFFLINE]) == 0
    output = capsys.readouterr().out
    rows = table()
    assert len(rows) == 10
    assert {row["priority"] for row in rows} == {"hot", "warm", "cold", "spam"}
    assert all(row["summary"].startswith("[fake LLM]") for row in rows)
    assert output.count("--- notification ---") == 9  # all but the spam
    assert "Processed 10 leads: 10 done" in output


def test_second_run_adds_nothing(capsys):
    for _ in range(2):
        assert cli.main(["process-file", str(EXAMPLES), *OFFLINE]) == 0
    assert len(table()) == 10
    assert capsys.readouterr().out.count("already received today") == 10


def test_show_and_retry_failed(capsys):
    cli.main(["process-file", str(EXAMPLES), *OFFLINE])
    storage = Storage(Path("data/leads.db"))
    lead_id = storage.ids_with_status(Status.DONE)[0]
    storage.finish(lead_id, Status.FAILED)
    storage.close()
    capsys.readouterr()

    assert cli.main(["retry-failed", *OFFLINE]) == 0
    assert "Processed 1 leads: 1 done" in capsys.readouterr().out
    assert len(table()) == 10
    assert cli.main(["show", lead_id]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert (shown["status"], shown["extraction"]["service"]) == ("done", "website")


def test_show_unknown_lead(capsys):
    assert cli.main(["show", "lead_0"]) == 1


def test_missing_api_key_is_explained(capsys):
    assert cli.main(["process-file", str(EXAMPLES)]) == 2
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().err


def test_broken_line_is_reported_by_number(folder, capsys):
    (folder / "bad.jsonl").write_text('{"message": "ok"}\n{"text": "no message"}\n')
    assert cli.main(["process-file", "bad.jsonl", *OFFLINE]) == 2
    assert "line 2" in capsys.readouterr().err


def test_send_samples_without_a_server(folder, capsys):
    (folder / "examples").mkdir()
    (folder / "examples" / "leads.jsonl").write_text('{"message": "Hi"}\n')
    assert cli.main(["send-samples", "--url", "http://127.0.0.1:9"]) == 1
    assert "does not answer" in capsys.readouterr().err


def test_default_settings():
    settings = load_settings({})
    assert (settings.model, settings.sheet_backend) == ("claude-haiku-5-5", "csv")
    assert settings.sheet_url is None


def test_google_settings(folder):
    file = folder / "account.json"
    file.write_text("{}")
    settings = load_settings(
        {
            "SHEET_BACKEND": "google",
            "GOOGLE_SERVICE_ACCOUNT_FILE": str(file),
            "GOOGLE_SHEET_ID": "abc",
        }
    )
    assert settings.sheet_url == "https://docs.google.com/spreadsheets/d/abc"


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({"SHEET_BACKEND": "excel"}, "csv or google"),
        ({"SHEET_BACKEND": "google"}, "GOOGLE_SHEET_ID"),
        ({"TELEGRAM_BOT_TOKEN": "1:x"}, "TELEGRAM_CHAT_ID"),
        ({"HOT_BUDGET": "many"}, "HOT_BUDGET"),
        ({"RATE_LIMIT_PER_MINUTE": "0"}, "RATE_LIMIT_PER_MINUTE"),
        (
            {
                "SHEET_BACKEND": "google",
                "GOOGLE_SHEET_ID": "abc",
                "GOOGLE_SERVICE_ACCOUNT_FILE": "missing.json",
            },
            "does not exist",
        ),
    ],
)
def test_wrong_settings(env, message):
    with pytest.raises(ConfigError, match=message):
        load_settings(env)


def test_secrets_are_not_in_the_repr():
    settings = load_settings({"ANTHROPIC_API_KEY": "sk-1", "WEBHOOK_SECRET": "s3cret"})
    assert "sk-1" not in repr(settings) and "s3cret" not in repr(settings)
