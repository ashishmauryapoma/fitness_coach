"""Google Sheets data formatting, schema management and safe writes (gspread mocked)."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

import database.sheets_client as sc
from database.exercise_repository import ExerciseRepository, entry_to_row, parse_log_row
from database.schema import EXERCISE_LOGS, SCHEMA
from utils.validators import ExerciseEntry

TZ = ZoneInfo("Asia/Kolkata")
SPEC_COLUMNS = ["Log_ID", "User_ID", "Date", "Timestamp", "Exercise_Name", "Category", "Sets", "Reps_Per_Set",
                "Total_Reps", "Weight_KG", "Distance_KM", "Duration_Minutes", "Notes", "Source", "Created_At"]


def test_exercise_log_columns_follow_spec_order():
    assert SCHEMA[EXERCISE_LOGS][:15] == SPEC_COLUMNS
    assert SCHEMA["Daily_Summary"][:11] == ["Date", "Total_Exercises", "Total_Exercise_Duration", "Walking_Distance",
                                           "Running_Distance", "Total_Pushups", "Total_Pullups", "Total_Squats",
                                           "Calories_Estimated", "Muscle_Groups_Trained", "Activity_Status"]
    assert len(SCHEMA) >= 8


def test_entry_to_row_formatting_and_round_trip():
    entry = ExerciseEntry(name="Push-ups", category="Chest", date=date(2026, 12, 8), sets=3,
                          reps_per_set=[15, 15, 15], total_reps=45, notes="felt good", assumptions=["x assumed"])
    ts = datetime(2026, 12, 8, 19, 5, 7, tzinfo=TZ)
    row = entry_to_row(111, entry, log_id="EX-1", timestamp=ts, created_at=ts, source="telegram")
    assert row["Date"] == "2026-12-08" and row["Reps_Per_Set"] == "15,15,15" and row["Total_Reps"] == 45
    assert row["Timestamp"] == "2026-12-08T19:05:07+05:30" and row["Status"] == "active"
    assert row["Weight_KG"] is None and row["Notes"] == "felt good | x assumed" and len(row["Fingerprint"]) == 16
    back = parse_log_row(row)
    assert back["reps_per_set"] == [15, 15, 15] and back["date"] == date(2026, 12, 8) and back["sets"] == 3


def test_parse_handles_sheet_value_types():
    # Sheets returns numbers as numbers, empty cells as "", single-rep lists as an int
    row = {"Log_ID": "EX-2", "User_ID": 111, "Date": "2026-12-08", "Exercise_Name": "Pull-ups", "Category": "Back",
           "Sets": 1, "Reps_Per_Set": 5, "Total_Reps": 5, "Weight_KG": "", "Distance_KM": "", "Duration_Minutes": "",
           "Created_At": "2026-12-08T10:00:00+05:30", "Status": ""}
    r = parse_log_row(row)
    assert r["reps_per_set"] == [5] and r["weight_kg"] is None and r["status"] == "active"


def test_in_memory_backend_append_update_and_history_preserved():
    backend = sc.InMemoryBackend()
    backend.ensure_schema()
    repo = ExerciseRepository(backend, TZ)
    e = ExerciseEntry(name="Squats", category="Legs", date=date(2026, 12, 8), total_reps=20)
    saved = repo.add_entries(111, [e], source="test")[0]
    assert repo.set_status(111, saved["log_id"], "superseded")
    all_rows = repo.list(111, include_inactive=True)
    assert len(all_rows) == 1 and all_rows[0]["total_reps"] == 20 and all_rows[0]["status"] == "superseded"
    assert repo.list(111) == []  # inactive hidden by default
    assert repo.list(222, include_inactive=True) == []  # other users' data isolated


def test_column_letters():
    assert sc._col_letter(0) == "A" and sc._col_letter(25) == "Z" and sc._col_letter(26) == "AA"


# ---- GoogleSheetsBackend against a fake gspread --------------------------------------------
class FakeWorksheet:
    def __init__(self, title, header=None):
        self.title = title
        self.values = [list(header)] if header else []
        self.col_count = 26

    def row_values(self, n):
        return list(self.values[n - 1]) if len(self.values) >= n else []

    def update(self, range_name, values, value_input_option):
        assert value_input_option == "RAW"
        if not self.values:
            self.values.append([])
        self.values[0] = list(values[0])

    def freeze(self, rows):
        pass

    def add_cols(self, n):
        self.col_count += n

    def get_all_values(self, value_render_option=None):
        return [list(r) for r in self.values]

    def append_rows(self, values, value_input_option, insert_data_option, table_range):
        assert value_input_option == "RAW"
        self.values.extend(list(v) for v in values)

    def batch_update(self, data, value_input_option):
        assert value_input_option == "RAW"
        for item in data:
            col = ord(item["range"][0]) - 65
            row = int(item["range"][1:])
            self.values[row - 1][col] = item["values"][0][0]

    def delete_rows(self, start, end):
        del self.values[start - 1:end]


class FakeSpreadsheet:
    def __init__(self):
        self.id = "sheet123"
        self.title = "AI Fitness Coach"
        self._ws = {"Sheet1": FakeWorksheet("Sheet1")}

    def worksheets(self):
        return list(self._ws.values())

    def add_worksheet(self, title, rows, cols):
        self._ws[title] = FakeWorksheet(title)
        return self._ws[title]

    def del_worksheet(self, ws):
        self._ws.pop(ws.title)


class FakeClient:
    def __init__(self):
        self.sheet = FakeSpreadsheet()
        self.created = 0

    def open_by_key(self, key):
        return self.sheet

    def open(self, title):
        import gspread

        raise gspread.exceptions.SpreadsheetNotFound("nope")

    def create(self, title):
        self.created += 1
        return self.sheet


@pytest.fixture
def fake_gspread(monkeypatch):
    client = FakeClient()
    import gspread

    monkeypatch.setattr(gspread, "service_account_from_dict", lambda info: client)
    return client


def test_google_backend_creates_schema_and_writes_raw(fake_gspread):
    backend = sc.GoogleSheetsBackend({"client_email": "x@y"}, spreadsheet_id="", cache_ttl_seconds=0)
    backend.ensure_schema()
    assert fake_gspread.created == 1  # spreadsheet auto-created when missing
    titles = {ws.title for ws in fake_gspread.sheet.worksheets()}
    assert set(SCHEMA) <= titles and "Sheet1" not in titles
    assert fake_gspread.sheet._ws[EXERCISE_LOGS].values[0] == SCHEMA[EXERCISE_LOGS]

    backend.append_rows("Bot_State", [{"User_ID": 1, "State_Key": "k", "Value_JSON": "=1+1", "Updated_At": "t"}])
    rows = backend.get_rows("Bot_State")
    assert rows[0]["Value_JSON"] == "=1+1" and rows[0]["_row"] == 2  # stored as literal text (RAW)
    backend.update_row_fields("Bot_State", 2, {"Value_JSON": "x"})
    assert backend.get_rows("Bot_State")[0]["Value_JSON"] == "x"
    backend.delete_rows("Bot_State", [2])
    assert backend.get_rows("Bot_State") == []


def test_google_backend_extends_older_header(fake_gspread):
    old = SCHEMA[EXERCISE_LOGS][:15]
    fake_gspread.sheet._ws[EXERCISE_LOGS] = FakeWorksheet(EXERCISE_LOGS, old)
    backend = sc.GoogleSheetsBackend({"client_email": "x@y"}, spreadsheet_id="sheet123")
    backend.ensure_schema()
    assert fake_gspread.sheet._ws[EXERCISE_LOGS].values[0] == SCHEMA[EXERCISE_LOGS]


def test_google_backend_refuses_unexpected_header(fake_gspread):
    fake_gspread.sheet._ws[EXERCISE_LOGS] = FakeWorksheet(EXERCISE_LOGS, ["Something", "Else"])
    backend = sc.GoogleSheetsBackend({"client_email": "x@y"}, spreadsheet_id="sheet123")
    with pytest.raises(sc.StorageError):
        backend.ensure_schema()


def test_google_backend_retries_rate_limits(fake_gspread, monkeypatch):
    import gspread

    monkeypatch.setattr(sc.time, "sleep", lambda s: None)
    backend = sc.GoogleSheetsBackend({"client_email": "x@y"}, spreadsheet_id="sheet123", max_retries=3)

    class Resp:
        status_code = 429

        def json(self):
            return {"error": {"code": 429, "message": "quota", "status": "RESOURCE_EXHAUSTED"}}

    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise gspread.exceptions.APIError(Resp())
        return "ok"

    assert backend._with_retry("test", flaky) == "ok" and calls["n"] == 3
    calls["n"] = -10
    with pytest.raises(sc.StorageError):
        backend._with_retry("test", flaky)
