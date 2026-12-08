"""Create/verify the spreadsheet and all worksheets, then print what to configure.

    python scripts/init_sheets.py
"""
import _bootstrap  # noqa: F401
from config import Config
from database.sheets_client import GoogleSheetsBackend
from database.schema import SCHEMA


def main() -> int:
    cfg = Config.from_env()
    if cfg.storage_backend != "sheets":
        print("STORAGE_BACKEND is not 'sheets'; nothing to do.")
        return 0
    backend = GoogleSheetsBackend(cfg.google_service_account_info, cfg.google_sheets_id,
                                  cfg.spreadsheet_title, cfg.share_spreadsheet_with)
    backend.ensure_schema()
    print(f"✅ Spreadsheet ready: https://docs.google.com/spreadsheets/d/{backend.spreadsheet_id}/edit")
    print(f"   Worksheets: {', '.join(SCHEMA)}")
    print(f"   Service account: {backend.service_account_email}")
    if not cfg.google_sheets_id:
        print(f"\nSet GOOGLE_SHEETS_ID={backend.spreadsheet_id} so this exact spreadsheet is always used.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
