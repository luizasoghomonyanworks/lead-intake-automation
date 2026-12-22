import csv
import json
from urllib.parse import parse_qs, unquote, urlsplit

import gspread
import pytest
import requests
from conftest import make_extraction, make_lead
from gspread.utils import ValueInputOption

from lead_intake.errors import StepError
from lead_intake.models import Priority
from lead_intake.sheets import (
    COLUMNS,
    CsvSheetWriter,
    GoogleSheetWriter,
    build_review_row,
    build_row,
    escape_formula,
    format_budget,
)


def row(lead_id="lead_1", **changes):
    return build_row(make_lead(id=lead_id), make_extraction(), Priority.WARM) | changes


def test_row_has_every_column():
    extraction = make_extraction(missing_info=["budget", "deadline"], deadline_text="in spring")
    result = build_row(make_lead(message="x" * 5000), extraction, Priority.HOT)
    assert list(result) == COLUMNS
    assert (result["priority"], result["missing_info"]) == ("hot", "budget; deadline")
    assert result["deadline"] == "in spring"
    assert len(result["raw_message"]) == 1000


def test_review_row_keeps_the_original_data():
    result = build_review_row(make_lead(name="Emma", email="emma@bakery"))
    assert result["priority"] == "NEEDS REVIEW"
    assert (result["contact_name"], result["email"]) == ("Emma", "emma@bakery")
    assert result["raw_message"] == "We need a website."


@pytest.mark.parametrize(
    ("low", "high", "expected"),
    [
        (4000, 5000, "4000-5000 USD"),
        (4000, 4000, "4000 USD"),
        (None, 99.5, "up to 99.50 USD"),
        (1000, None, "from 1000 USD"),
        (None, None, ""),
    ],
)
def test_budget_format(low, high, expected):
    extraction = make_extraction(budget_min=low, budget_max=high, budget_currency="USD")
    assert format_budget(extraction) == expected


# --- CSV ---


@pytest.fixture
def path(tmp_path):
    return tmp_path / "data" / "leads.csv"


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


async def test_csv_header_is_written_once(path):
    refs = [await CsvSheetWriter(path).append(row(f"lead_{n}")) for n in (1, 2)]
    assert refs == ["leads.csv row 2", "leads.csv row 3"]
    text = path.read_text(encoding="utf-8")
    assert text.count("received_at") == 1
    assert text.count("\ufeff") == 1
    assert [r["lead_id"] for r in read(path)] == ["lead_1", "lead_2"]


async def test_csv_same_lead_is_not_written_twice(path):
    writer = CsvSheetWriter(path)
    await writer.append(row("lead_1", raw_message="two\nlines"))
    await writer.append(row("lead_2"))
    assert await writer.append(row("lead_1")) == "leads.csv row 2"
    assert len(read(path)) == 2


@pytest.mark.parametrize("value", ["=1+1", "+1555", "-5", "@SUM(A1)", " =1+1", "\t=1+1"])
def test_formulas_are_escaped(value):
    assert escape_formula(value) == "'" + value


def test_normal_text_is_not_escaped():
    assert escape_formula("a=b") == "a=b"


async def test_csv_cells_are_escaped(path):
    await CsvSheetWriter(path).append(row(raw_message='=HYPERLINK("http://evil.example")'))
    assert read(path)[0]["raw_message"] == '\'=HYPERLINK("http://evil.example")'


async def test_csv_with_another_header_is_not_touched(path):
    path.parent.mkdir()
    path.write_text("name,phone\n")
    with pytest.raises(StepError, match="header") as caught:
        await CsvSheetWriter(path).append(row())
    assert not caught.value.temporary
    assert path.read_text() == "name,phone\n"


async def test_csv_disk_error_is_temporary(tmp_path):
    with pytest.raises(StepError) as caught:
        await CsvSheetWriter(tmp_path).append(row())  # a folder instead of a file
    assert caught.value.temporary


# --- Google Sheets ---


class FakeWorksheet:
    title = "Leads"

    def __init__(self, *rows):
        self.rows = [list(r) for r in rows]
        self.modes = []

    def row_values(self, number):
        return self.rows[number - 1] if len(self.rows) >= number else []

    def col_values(self, number):
        return [r[number - 1] for r in self.rows]

    def update(self, values, range_name, *, value_input_option):
        assert range_name == "A1"
        self.modes.append(value_input_option)
        self.rows[:1] = values

    def append_row(self, values, *, value_input_option, insert_data_option, table_range):
        self.modes.append(value_input_option)
        self.rows.append(values)
        return {"updates": {"updatedRange": f"Leads!A{len(self.rows)}:P{len(self.rows)}"}}


async def test_google_header_is_added_once_and_everything_is_raw():
    worksheet = FakeWorksheet()
    writer = GoogleSheetWriter(lambda: worksheet)
    assert await writer.append(row("lead_1", summary="=1+1")) == "Leads!A2:P2"
    assert await writer.append(row("lead_2")) == "Leads!A3:P3"
    assert worksheet.rows[0] == COLUMNS
    assert worksheet.rows[1][COLUMNS.index("summary")] == "=1+1"
    assert worksheet.modes == [ValueInputOption.raw] * 3


async def test_google_same_lead_is_not_written_twice():
    worksheet = FakeWorksheet(COLUMNS)
    writer = GoogleSheetWriter(lambda: worksheet)
    await writer.append(row("lead_1"))
    assert await writer.append(row("lead_1")) == "Leads row 2"
    assert len(worksheet.rows) == 2


async def test_google_sheet_with_another_header_is_not_touched():
    worksheet = FakeWorksheet(["name", "phone"])
    with pytest.raises(StepError, match="header"):
        await GoogleSheetWriter(lambda: worksheet).append(row())
    assert worksheet.rows == [["name", "phone"]]


def google_error(status):
    response = requests.Response()
    response.status_code = status
    response._content = b'{"error": {"code": %d, "message": "simulated"}}' % status
    return gspread.exceptions.APIError(response)


@pytest.mark.parametrize(
    ("error", "temporary"),
    [
        (google_error(429), True),
        (google_error(503), True),
        (google_error(400), False),
        (requests.ConnectionError(), True),
        (gspread.WorksheetNotFound("Leads"), False),
        (PermissionError(), False),
    ],
)
async def test_google_errors(error, temporary):
    def fail():
        raise error

    with pytest.raises(StepError, match="Google Sheets") as caught:
        await GoogleSheetWriter(fail).append(row())
    assert caught.value.temporary is temporary


class SheetsApi(requests.adapters.BaseAdapter):
    """A tiny Sheets API below the real gspread library."""

    def __init__(self):
        super().__init__()
        self.rows = []
        self.modes = []

    def send(self, request, **kwargs):
        url = urlsplit(request.url)
        cells = unquote(url.path).rpartition("!")[2]
        if "/values/" not in url.path:
            grid = {"rowCount": 1000, "columnCount": 26}
            tab = {"sheetId": 0, "title": "Leads", "index": 0, "gridProperties": grid}
            body = {"properties": {"title": "CRM"}, "sheets": [{"properties": tab}]}
        elif request.method == "GET":
            columns = [[r[1] for r in self.rows]] if cells.startswith("B") else self.rows[:1]
            body = {"range": "Leads!A1:P9", **({"values": columns} if self.rows else {})}
        else:
            self.modes.append(parse_qs(url.query)["valueInputOption"])
            self.rows += json.loads(request.body)["values"]
            body = {"updates": {"updatedRange": f"Leads!A{len(self.rows)}:P{len(self.rows)}"}}
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps(body).encode()
        return response

    def close(self):
        pass


async def test_google_writer_with_the_real_gspread_library():
    api = SheetsApi()
    session = requests.Session()
    session.mount("https://", api)
    client = gspread.Client(auth=None, session=session)
    writer = GoogleSheetWriter(lambda: client.open_by_key("abc").worksheet("Leads"))
    assert await writer.append(row("lead_1")) == "Leads!A2:P2"
    assert await writer.append(row("lead_1")) == "Leads row 2"
    assert await writer.append(row("lead_2")) == "Leads!A3:P3"
    assert api.rows[0] == COLUMNS
    assert [r[1] for r in api.rows[1:]] == ["lead_1", "lead_2"]
    assert api.modes == [["RAW"]] * 3
