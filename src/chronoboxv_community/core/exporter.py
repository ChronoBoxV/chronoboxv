"""Pure local read-only chat exporter: HTML, JSON, CSV, TXT, and Excel (.xlsx)."""
from __future__ import annotations

import csv
import html
import io
import json
from pathlib import Path
from typing import Any

from .reader import load_contacts_map, read_messages
from .xlsx_export import build_xlsx_workbook


def export_conversation(
    account_dir: Path,
    username: str,
    *,
    fmt: str = "html",
    limit: int = 5000,
) -> tuple[bytes, str, str]:
    """Return ``(payload_bytes, media_type, filename)`` for *username*."""
    fmt_norm = str(fmt or "html").strip().lower()
    contacts = load_contacts_map(account_dir)
    display_name = contacts.get(username, {}).get("displayName", username)
    data = read_messages(account_dir, username, limit=limit, offset=0, order="asc")
    messages: list[dict[str, Any]] = data["messages"]
    safe_base = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in username)[:64] or "chat"

    if fmt_norm == "json":
        payload = json.dumps(
            {"account": account_dir.name, "username": username, "displayName": display_name, "messages": messages},
            ensure_ascii=False,
            indent=2,
        ).encode("utf-8")
        return payload, "application/json; charset=utf-8", f"{safe_base}.json"

    if fmt_norm == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["时间", "方向", "发送者", "类型", "内容"])
        for m in messages:
            writer.writerow([m["createTimeIso"], "发送" if m["isSent"] else "接收", m["sender"], m["typeLabel"], m["content"]])
        return buf.getvalue().encode("utf-8-sig"), "text/csv; charset=utf-8", f"{safe_base}.csv"

    if fmt_norm == "txt":
        lines = [f"# {display_name} ({username}) — 共 {len(messages)} 条消息\n"]
        for m in messages:
            who = "我" if m["isSent"] else m["sender"]
            lines.append(f"[{m['createTimeIso']}] {who} ({m['typeLabel']}): {m['content']}")
        return ("\n".join(lines) + "\n").encode("utf-8"), "text/plain; charset=utf-8", f"{safe_base}.txt"

    if fmt_norm == "xlsx":
        rows = [
            [m["createTimeIso"], "发送" if m["isSent"] else "接收", m["sender"], m["typeLabel"], m["content"]]
            for m in messages
        ]
        payload = build_xlsx_workbook(
            [("聊天记录", ["时间", "方向", "发送者", "类型", "内容"], rows)]
        )
        return (
            payload,
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            f"{safe_base}.xlsx",
        )

    # Default: standalone readable HTML archive
    items_html = []
    for m in messages:
        side = "sent" if m["isSent"] else "recv"
        items_html.append(
            f'<div class="msg {side}"><div class="meta">{html.escape(m["createTimeIso"])} · '
            f'{html.escape("我" if m["isSent"] else m["sender"])} · {html.escape(m["typeLabel"])}</div>'
            f'<div class="bubble">{html.escape(m["content"])}</div></div>'
        )
    doc = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(display_name)} — ChronoBoxV 聊天记录归档</title>
<style>
body{{margin:0;background:#f4f7f5;color:#14261e;font:14px/1.6 system-ui,-apple-system,sans-serif}}
header{{position:sticky;top:0;background:#0e5f3d;color:#fff;padding:14px 20px;font-weight:600}}
main{{max-width:860px;margin:20px auto;padding:0 16px;display:flex;flex-direction:column;gap:12px}}
.msg{{display:flex;flex-direction:column;max-width:78%}}.msg.sent{{align-self:flex-end;align-items:flex-end}}
.meta{{font-size:11px;color:#63776c;margin-bottom:3px}}
.bubble{{padding:9px 13px;border-radius:10px;background:#fff;border:1px solid #dde6e1;white-space:pre-wrap;word-break:break-word}}
.msg.sent .bubble{{background:#d9f7e4;border-color:#b2e8c6}}
</style></head><body>
<header>{html.escape(display_name)} ({html.escape(username)}) · 共 {len(messages)} 条本地归档消息</header>
<main>{"".join(items_html)}</main></body></html>"""
    return doc.encode("utf-8"), "text/html; charset=utf-8", f"{safe_base}.html"
