"""Google Drive file fetching — returns individual DataFrames per file."""

from __future__ import annotations

import io
import time

import pandas as pd
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

from config import SHEET_IDS, SHEET_TAB_NAMES, CACHE_SECONDS

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets.readonly",
    "https://www.googleapis.com/auth/drive.readonly",
]

_cache: dict = {}
_drive_svc = None
_sheets_svc = None


def _creds():
    return service_account.Credentials.from_service_account_file(
        "service_account.json", scopes=SCOPES
    )


def _drive():
    global _drive_svc
    if _drive_svc is None:
        _drive_svc = build("drive", "v3", credentials=_creds())
    return _drive_svc


def _sheets():
    global _sheets_svc
    if _sheets_svc is None:
        _sheets_svc = build("sheets", "v4", credentials=_creds())
    return _sheets_svc


def _fetch(file_id: str, tab_name=None) -> pd.DataFrame:
    meta = _drive().files().get(fileId=file_id, fields="mimeType,name").execute()
    mime = meta.get("mimeType", "")
    name = meta.get("name", file_id)
    print(f"[sheets] {name} ({mime})")

    if mime == "application/vnd.google-apps.spreadsheet":
        # Native Google Sheet
        svc = _sheets()
        sheet_meta = svc.spreadsheets().get(spreadsheetId=file_id).execute()
        target = tab_name or sheet_meta["sheets"][0]["properties"]["title"]
        result = svc.spreadsheets().values().get(
            spreadsheetId=file_id, range=f"'{target}'"
        ).execute()
        rows = result.get("values", [])
        if not rows:
            return pd.DataFrame()
        headers, data = rows[0], rows[1:]
        data = [r + [""] * (len(headers) - len(r)) for r in data]
        return pd.DataFrame(data, columns=headers).fillna("").astype(str)
    else:
        # Excel file — download via Drive
        req = _drive().files().get_media(fileId=file_id)
        buf = io.BytesIO()
        dl = MediaIoBaseDownload(buf, req)
        done = False
        while not done:
            _, done = dl.next_chunk()
        buf.seek(0)
        df = pd.read_excel(buf, sheet_name=tab_name or 0)
        return df.fillna("").astype(str)


def _cached(file_id: str, tab_name=None) -> pd.DataFrame:
    now = time.time()
    if file_id in _cache and now - _cache[file_id][0] < CACHE_SECONDS:
        return _cache[file_id][1]
    df = _fetch(file_id, tab_name)
    _cache[file_id] = (now, df)
    return df


def load_sheets() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Return (customers_df, order_items_df, orders_df)."""
    tabs = SHEET_TAB_NAMES + [None] * max(0, 3 - len(SHEET_TAB_NAMES))
    dfs = []
    for i, sid in enumerate(SHEET_IDS):
        try:
            df = _cached(sid, tabs[i])
            print(f"[sheets] {len(df)} rows from {sid}")
            dfs.append(df)
        except Exception as e:
            print(f"[sheets] Error {sid}: {e}")
            dfs.append(pd.DataFrame())
    while len(dfs) < 3:
        dfs.append(pd.DataFrame())
    return dfs[0], dfs[1], dfs[2]


def clear_cache():
    global _cache
    _cache = {}
