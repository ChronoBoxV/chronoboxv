"""ChronoBoxV Community Edition — Pure local read-only FastAPI server."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from . import __version__
from .core.decrypt import decrypt_account_directory
from .core.exporter import export_conversation
from .core.reader import (
    build_analytics,
    get_data_root,
    list_accounts,
    list_sessions,
    load_contacts_map,
    read_messages,
    read_sns_timeline,
    resolve_account_dir,
    search_messages,
)
from .core.wechat_detection import detect_wechat_installation

app = FastAPI(
    title="ChronoBoxV Community Edition",
    description="开源免费本地只读微信数据分析工具（解密 · 浏览 · 全文搜索 · 统计分析 · 5 格式导出）",
    version=__version__,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

WEB_INDEX = Path(__file__).resolve().parent / "web" / "index.html"


class DecryptRequest(BaseModel):
    db_storage_dir: str
    key_hex: str
    account_name: Optional[str] = None


@app.get("/", include_in_schema=False)
def index_page():
    if WEB_INDEX.is_file():
        return FileResponse(str(WEB_INDEX), media_type="text/html; charset=utf-8")
    return {"name": "ChronoBoxV Community Edition", "version": __version__, "docs": "/docs"}


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "edition": "community-readonly",
        "version": __version__,
        "dataRoot": str(get_data_root()),
    }


@app.get("/api/detect")
def detect_local_wechat():
    return detect_wechat_installation()


@app.post("/api/decrypt")
def decrypt_local_databases(body: DecryptRequest):
    src = Path(body.db_storage_dir).expanduser()
    if not src.is_dir():
        raise HTTPException(400, f"目录不存在：{src}")
    acct = (body.account_name or src.parent.name or "default_account").strip()
    out_dir = get_data_root() / Path(acct).name
    try:
        return decrypt_account_directory(src, out_dir, body.key_hex, account_name=acct)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(500, f"解密失败：{exc}") from exc


@app.get("/api/accounts")
def api_accounts():
    return {"dataRoot": str(get_data_root()), "accounts": list_accounts()}


@app.get("/api/sessions")
def api_sessions(
    account: Optional[str] = None,
    limit: int = Query(200, ge=1, le=2000),
    keyword: str = "",
):
    try:
        account_dir = resolve_account_dir(account)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"account": account_dir.name, "sessions": list_sessions(account_dir, limit=limit, keyword=keyword)}


@app.get("/api/contacts")
def api_contacts(account: Optional[str] = None, keyword: str = ""):
    try:
        account_dir = resolve_account_dir(account)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    kw = keyword.strip().lower()
    items = list(load_contacts_map(account_dir).values())
    if kw:
        items = [c for c in items if kw in c["displayName"].lower() or kw in c["username"].lower()]
    return {"account": account_dir.name, "total": len(items), "contacts": items}


@app.get("/api/messages")
def api_messages(
    username: str,
    account: Optional[str] = None,
    limit: int = Query(100, ge=1, le=2000),
    offset: int = Query(0, ge=0),
    order: str = Query("desc", pattern="^(asc|desc)$"),
):
    try:
        account_dir = resolve_account_dir(account)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return read_messages(account_dir, username, limit=limit, offset=offset, order=order)


@app.get("/api/search")
def api_search(
    q: str,
    account: Optional[str] = None,
    username: Optional[str] = None,
    limit: int = Query(100, ge=1, le=500),
):
    try:
        account_dir = resolve_account_dir(account)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return search_messages(account_dir, q, username=username, limit=limit)


@app.get("/api/sns/timeline")
def api_sns_timeline(
    account: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    try:
        account_dir = resolve_account_dir(account)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return read_sns_timeline(account_dir, limit=limit, offset=offset)


@app.get("/api/analytics/overview")
def api_analytics(account: Optional[str] = None, year: Optional[int] = None):
    try:
        account_dir = resolve_account_dir(account)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return build_analytics(account_dir, year=year)


@app.get("/api/export/{fmt}")
def api_export(
    fmt: str,
    username: str,
    account: Optional[str] = None,
    limit: int = Query(5000, ge=1, le=50000),
):
    if fmt.lower() not in {"html", "json", "csv", "txt", "xlsx"}:
        raise HTTPException(400, "Unsupported format. Use html, json, csv, txt, or xlsx.")
    try:
        account_dir = resolve_account_dir(account)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    payload, media_type, filename = export_conversation(account_dir, username, fmt=fmt, limit=limit)
    return Response(
        content=payload,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
