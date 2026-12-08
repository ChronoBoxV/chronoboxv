"""Strict read-only SQLite analyzer for decrypted local WeChat databases.

Every database connection opens with ``mode=ro`` URI semantics so existing
archives are never mutated.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
from typing import Any
import xml.etree.ElementTree as ET

try:
    import zstandard as _zstd
except Exception:  # pragma: no cover
    _zstd = None

_ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
_WORD_RE = re.compile(r"[\u4e00-\u9fff]{2,6}|[A-Za-z][A-Za-z0-9_]{2,20}")
_STOP_WORDS = {
    "http", "https", "www", "com", "msg", "xml", "type", "title", "des", "url",
    "null", "none", "true", "false", "wxid", "appmsg", "cdnurl", "thumb",
    "什么", "没有", "一个", "不是", "这个", "那个", "可以", "就是", "一下", "我们", "你们", "他们", "已经", "现在", "知道", "还是", "觉得",
}

MSG_TYPE_LABELS: dict[int, str] = {
    1: "文本",
    3: "图片",
    34: "语音",
    42: "名片",
    43: "视频",
    47: "表情",
    48: "位置",
    49: "卡片/文件/链接",
    50: "音视频通话",
    10000: "系统消息",
    10002: "系统通知",
}


def get_data_root() -> Path:
    env = str(os.environ.get("CHRONOBOXV_DATA_DIR") or "").strip()
    if env:
        return Path(env).expanduser().resolve()
    return (Path.cwd() / "output" / "databases").resolve()


def _connect_ro(db_path: Path) -> sqlite3.Connection:
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    return conn


def _decode_content(raw: Any) -> str:
    if raw is None:
        return ""
    if isinstance(raw, memoryview):
        raw = raw.tobytes()
    if isinstance(raw, (bytes, bytearray)):
        data = bytes(raw)
        if data.startswith(_ZSTD_MAGIC) and _zstd is not None:
            try:
                data = _zstd.ZstdDecompressor().decompress(data)
            except Exception:
                pass
        return data.decode("utf-8", errors="replace")
    return str(raw)


def _table_names(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return [str(r[0]) for r in rows]


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    quoted = '"' + table.replace('"', '""') + '"'
    rows = conn.execute(f"PRAGMA table_info({quoted})").fetchall()
    return {str(r[1]) for r in rows}


def _iter_message_dbs(account_dir: Path) -> list[Path]:
    dbs = sorted(
        p
        for p in account_dir.glob("message_*.db")
        if p.is_file() and not p.name.endswith("_fts.db") and "resource" not in p.name.lower()
    )
    single = account_dir / "message.db"
    if single.is_file() and single not in dbs:
        dbs.insert(0, single)
    return dbs


def list_accounts(data_root: Path | None = None) -> list[dict[str, Any]]:
    root = Path(data_root) if data_root is not None else get_data_root()
    if not root.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for entry in sorted(root.iterdir()):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        has_db = any(entry.glob("*.db"))
        if not has_db:
            continue
        meta_file = entry / "_source.json"
        meta: dict[str, Any] = {}
        if meta_file.is_file():
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
            except Exception:
                meta = {}
        out.append(
            {
                "account": entry.name,
                "path": str(entry),
                "hasSessionDb": (entry / "session.db").is_file(),
                "hasContactDb": (entry / "contact.db").is_file(),
                "hasSnsDb": (entry / "sns.db").is_file(),
                "messageDbCount": len(_iter_message_dbs(entry)),
                "sourceMeta": meta,
            }
        )
    return out


def resolve_account_dir(account: str | None = None, data_root: Path | None = None) -> Path:
    root = Path(data_root) if data_root is not None else get_data_root()
    accounts = list_accounts(root)
    if account:
        clean = Path(str(account).strip()).name
        candidate = root / clean
        if candidate.is_dir():
            return candidate
        raise FileNotFoundError(f"Account directory not found: {clean}")
    if not accounts:
        raise FileNotFoundError("No decrypted local WeChat accounts found.")
    return Path(accounts[0]["path"])


def load_contacts_map(account_dir: Path) -> dict[str, dict[str, Any]]:
    contact_db = account_dir / "contact.db"
    if not contact_db.is_file():
        return {}
    contacts: dict[str, dict[str, Any]] = {}
    conn = _connect_ro(contact_db)
    try:
        tables = _table_names(conn)
        table = "contact" if "contact" in tables else ("Contact" if "Contact" in tables else None)
        if not table:
            return {}
        cols = _table_columns(conn, table)
        user_col = "username" if "username" in cols else ("UserName" if "UserName" in cols else None)
        if not user_col:
            return {}
        select_cols = [user_col]
        for opt in ("remark", "nick_name", "alias", "small_head_url", "big_head_url", "Remark", "NickName", "Alias"):
            if opt in cols and opt not in select_cols:
                select_cols.append(opt)
        sql = f"SELECT {', '.join(select_cols)} FROM {table}"
        for row in conn.execute(sql).fetchall():
            d = dict(row)
            uname = str(d.get(user_col) or "").strip()
            if not uname:
                continue
            remark = str(d.get("remark") or d.get("Remark") or "").strip()
            nick = str(d.get("nick_name") or d.get("NickName") or "").strip()
            alias = str(d.get("alias") or d.get("Alias") or "").strip()
            contacts[uname] = {
                "username": uname,
                "displayName": remark or nick or alias or uname,
                "remark": remark,
                "nickname": nick,
                "alias": alias,
                "isGroup": uname.endswith("@chatroom"),
            }
    finally:
        conn.close()
    return contacts


def list_sessions(account_dir: Path, *, limit: int = 200, keyword: str = "") -> list[dict[str, Any]]:
    contacts = load_contacts_map(account_dir)
    session_db = account_dir / "session.db"
    sessions: list[dict[str, Any]] = []
    kw = str(keyword or "").strip().lower()

    if session_db.is_file():
        conn = _connect_ro(session_db)
        try:
            tables = _table_names(conn)
            table = "SessionTable" if "SessionTable" in tables else ("Session" if "Session" in tables else None)
            if table:
                cols = _table_columns(conn, table)
                user_col = "username" if "username" in cols else ("strUsrName" if "strUsrName" in cols else None)
                ts_col = "sort_timestamp" if "sort_timestamp" in cols else ("last_timestamp" if "last_timestamp" in cols else ("nTime" if "nTime" in cols else None))
                sum_col = "summary" if "summary" in cols else ("strContent" if "strContent" in cols else None)
                if user_col:
                    order_sql = f" ORDER BY {ts_col} DESC" if ts_col else ""
                    rows = conn.execute(f"SELECT * FROM {table}{order_sql}").fetchall()
                    for row in rows:
                        d = dict(row)
                        uname = str(d.get(user_col) or "").strip()
                        if not uname:
                            continue
                        info = contacts.get(uname, {})
                        display = info.get("displayName") or uname
                        summary = _decode_content(d.get(sum_col)) if sum_col else ""
                        if kw and kw not in uname.lower() and kw not in display.lower() and kw not in summary.lower():
                            continue
                        ts = int(d.get(ts_col) or 0) if ts_col else 0
                        sessions.append(
                            {
                                "username": uname,
                                "displayName": display,
                                "isGroup": uname.endswith("@chatroom"),
                                "lastTimestamp": ts,
                                "summary": summary[:160],
                                "unreadCount": int(d.get("unread_count") or 0),
                            }
                        )
                        if len(sessions) >= max(1, min(int(limit), 2000)):
                            break
        finally:
            conn.close()

    if not sessions:
        # Fallback: infer sessions directly from Name2Id across message_*.db
        seen: set[str] = set()
        for db in _iter_message_dbs(account_dir):
            conn = _connect_ro(db)
            try:
                if "Name2Id" in _table_names(conn):
                    for row in conn.execute("SELECT user_name FROM Name2Id").fetchall():
                        uname = str(row[0] or "").strip()
                        if not uname or uname in seen:
                            continue
                        seen.add(uname)
                        info = contacts.get(uname, {})
                        display = info.get("displayName") or uname
                        if kw and kw not in uname.lower() and kw not in display.lower():
                            continue
                        sessions.append(
                            {
                                "username": uname,
                                "displayName": display,
                                "isGroup": uname.endswith("@chatroom"),
                                "lastTimestamp": 0,
                                "summary": "",
                                "unreadCount": 0,
                            }
                        )
            finally:
                conn.close()
    return sessions[: max(1, min(int(limit), 2000))]


def _resolve_msg_table(conn: sqlite3.Connection, username: str) -> str | None:
    expected = "Msg_" + hashlib.md5(username.encode("utf-8")).hexdigest()
    tables = _table_names(conn)
    table_map = {t.lower(): t for t in tables}
    if expected.lower() in table_map:
        return table_map[expected.lower()]
    return None


def _normalize_msg_row(row: dict[str, Any], *, username: str, id_to_user: dict[int, str], self_username: str) -> dict[str, Any]:
    local_id = int(row.get("local_id") or row.get("localId") or 0)
    server_id = str(row.get("server_id") or row.get("MsgSvrID") or "")
    msg_type = int(row.get("local_type") or row.get("Type") or 0)
    create_time = int(row.get("create_time") or row.get("CreateTime") or 0)
    content = _decode_content(row.get("message_content") if "message_content" in row else row.get("StrContent"))
    real_sender_id = row.get("real_sender_id")
    sender = id_to_user.get(int(real_sender_id), "") if real_sender_id is not None else str(row.get("sender") or "")
    is_sent = bool(sender and self_username and sender == self_username)
    if "is_sender" in row and row.get("is_sender") is not None:
        is_sent = bool(int(row["is_sender"]))
    elif "IsSender" in row and row.get("IsSender") is not None:
        is_sent = bool(int(row["IsSender"]))
    return {
        "id": f"{local_id}:{server_id}" if server_id else str(local_id),
        "localId": local_id,
        "serverId": server_id,
        "username": username,
        "sender": sender or (self_username if is_sent else username),
        "isSent": is_sent,
        "type": msg_type,
        "typeLabel": MSG_TYPE_LABELS.get(msg_type, f"类型 {msg_type}"),
        "createTime": create_time,
        "createTimeIso": datetime.fromtimestamp(create_time).strftime("%Y-%m-%d %H:%M:%S") if create_time > 0 else "",
        "content": content,
    }


def _load_id_to_user(conn: sqlite3.Connection) -> dict[int, str]:
    if "Name2Id" not in _table_names(conn):
        return {}
    cols = _table_columns(conn, "Name2Id")
    if "user_name" not in cols:
        return {}
    out: dict[int, str] = {}
    for row in conn.execute("SELECT rowid, user_name FROM Name2Id").fetchall():
        out[int(row[0])] = str(row[1] or "")
    return out


def read_messages(
    account_dir: Path,
    username: str,
    *,
    limit: int = 100,
    offset: int = 0,
    order: str = "desc",
) -> dict[str, Any]:
    clean_user = str(username or "").strip()
    if not clean_user:
        return {"username": "", "total": 0, "messages": []}
    self_username = account_dir.name
    all_rows: list[dict[str, Any]] = []

    for db in _iter_message_dbs(account_dir):
        conn = _connect_ro(db)
        try:
            table = _resolve_msg_table(conn, clean_user)
            if not table:
                continue
            id_map = _load_id_to_user(conn)
            quoted = '"' + table.replace('"', '""') + '"'
            rows = conn.execute(f"SELECT * FROM {quoted}").fetchall()
            for r in rows:
                all_rows.append(
                    _normalize_msg_row(dict(r), username=clean_user, id_to_user=id_map, self_username=self_username)
                )
        finally:
            conn.close()

    # Deduplicate by (serverId or localId, createTime)
    seen: set[tuple[Any, ...]] = set()
    deduped: list[dict[str, Any]] = []
    for item in all_rows:
        key = ("srv", item["serverId"]) if item["serverId"] and item["serverId"] != "0" else ("loc", item["localId"], item["createTime"])
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)

    reverse = str(order).lower() != "asc"
    deduped.sort(key=lambda m: (m["createTime"], m["localId"]), reverse=reverse)
    total = len(deduped)
    sliced = deduped[max(0, int(offset)) : max(0, int(offset)) + max(1, min(int(limit), 5000))]
    return {"username": clean_user, "total": total, "messages": sliced}


def search_messages(
    account_dir: Path,
    query: str,
    *,
    username: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    q = str(query or "").strip().lower()
    if not q:
        return {"query": "", "total": 0, "hits": []}
    contacts = load_contacts_map(account_dir)
    self_username = account_dir.name
    hits: list[dict[str, Any]] = []
    max_hits = max(1, min(int(limit), 500))

    target_users = [username.strip()] if username and username.strip() else None

    for db in _iter_message_dbs(account_dir):
        conn = _connect_ro(db)
        try:
            id_map = _load_id_to_user(conn)
            md5_to_user = {hashlib.md5(u.encode("utf-8")).hexdigest().lower(): u for u in id_map.values() if u}
            for u in contacts:
                md5_to_user.setdefault(hashlib.md5(u.encode("utf-8")).hexdigest().lower(), u)

            for table in _table_names(conn):
                if not table.lower().startswith("msg_"):
                    continue
                md5_part = table[4:].lower()
                peer = md5_to_user.get(md5_part, table)
                if target_users is not None and peer not in target_users:
                    continue
                quoted = '"' + table.replace('"', '""') + '"'
                for row in conn.execute(f"SELECT * FROM {quoted}").fetchall():
                    msg = _normalize_msg_row(dict(row), username=peer, id_to_user=id_map, self_username=self_username)
                    if q in msg["content"].lower():
                        msg["displayName"] = contacts.get(peer, {}).get("displayName", peer)
                        hits.append(msg)
                        if len(hits) >= max_hits * 4:
                            break
        finally:
            conn.close()

    hits.sort(key=lambda m: (m["createTime"], m["localId"]), reverse=True)
    return {"query": query, "total": len(hits), "hits": hits[:max_hits]}


def read_sns_timeline(account_dir: Path, *, limit: int = 50, offset: int = 0) -> dict[str, Any]:
    sns_db = account_dir / "sns.db"
    if not sns_db.is_file():
        return {"total": 0, "posts": []}
    contacts = load_contacts_map(account_dir)
    conn = _connect_ro(sns_db)
    posts: list[dict[str, Any]] = []
    try:
        tables = _table_names(conn)
        table = "SnsTimeLine" if "SnsTimeLine" in tables else None
        if not table:
            return {"total": 0, "posts": []}
        total = int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
        rows = conn.execute(
            f"SELECT tid, user_name, content FROM {table} ORDER BY tid DESC LIMIT ? OFFSET ?",
            (max(1, min(int(limit), 200)), max(0, int(offset))),
        ).fetchall()
        for row in rows:
            xml_text = _decode_content(row["content"])
            desc = ""
            create_time = 0
            try:
                root = ET.fromstring(xml_text)
                desc = (root.findtext("contentDesc") or "").strip()
                create_time = int(root.findtext("createTime") or 0)
            except Exception:
                desc = xml_text[:200]
            uname = str(row["user_name"] or "")
            posts.append(
                {
                    "id": str(row["tid"]),
                    "username": uname,
                    "displayName": contacts.get(uname, {}).get("displayName", uname),
                    "createTime": create_time,
                    "createTimeIso": datetime.fromtimestamp(create_time).strftime("%Y-%m-%d %H:%M:%S") if create_time > 0 else "",
                    "content": desc,
                }
            )
    finally:
        conn.close()
    return {"total": total, "posts": posts}


def build_analytics(account_dir: Path, *, year: int | None = None) -> dict[str, Any]:
    """Compute pure local chat statistics, 7x24 heatmap, top contacts & keyword frequency."""
    contacts = load_contacts_map(account_dir)
    self_username = account_dir.name

    total_messages = 0
    sent_messages = 0
    received_messages = 0
    type_counts: Counter[str] = Counter()
    peer_counts: Counter[str] = Counter()
    daily_counts: Counter[str] = Counter()
    heatmap = [[0 for _ in range(24)] for _ in range(7)]  # 0=Mon .. 6=Sun
    word_counts: Counter[str] = Counter()
    active_days: set[str] = set()

    for db in _iter_message_dbs(account_dir):
        conn = _connect_ro(db)
        try:
            id_map = _load_id_to_user(conn)
            md5_to_user = {hashlib.md5(u.encode("utf-8")).hexdigest().lower(): u for u in id_map.values() if u}
            for u in contacts:
                md5_to_user.setdefault(hashlib.md5(u.encode("utf-8")).hexdigest().lower(), u)

            for table in _table_names(conn):
                if not table.lower().startswith("msg_"):
                    continue
                peer = md5_to_user.get(table[4:].lower(), table)
                quoted = '"' + table.replace('"', '""') + '"'
                for row in conn.execute(f"SELECT * FROM {quoted}").fetchall():
                    msg = _normalize_msg_row(dict(row), username=peer, id_to_user=id_map, self_username=self_username)
                    ts = msg["createTime"]
                    if ts > 0:
                        dt = datetime.fromtimestamp(ts)
                        if year is not None and dt.year != year:
                            continue
                        day_key = dt.strftime("%Y-%m-%d")
                        active_days.add(day_key)
                        daily_counts[day_key] += 1
                        heatmap[dt.weekday()][dt.hour] += 1
                    elif year is not None:
                        continue

                    total_messages += 1
                    if msg["isSent"]:
                        sent_messages += 1
                    else:
                        received_messages += 1
                    type_counts[msg["typeLabel"]] += 1
                    peer_counts[peer] += 1
                    if msg["type"] == 1 and msg["content"]:
                        for token in _WORD_RE.findall(msg["content"]):
                            low = token.lower()
                            if low not in _STOP_WORDS:
                                word_counts[low] += 1
        finally:
            conn.close()

    top_contacts = [
        {
            "username": peer,
            "displayName": contacts.get(peer, {}).get("displayName", peer),
            "count": count,
        }
        for peer, count in peer_counts.most_common(15)
    ]

    return {
        "account": account_dir.name,
        "year": year,
        "totalMessages": total_messages,
        "sentMessages": sent_messages,
        "receivedMessages": received_messages,
        "activeDays": len(active_days),
        "conversationCount": len(peer_counts),
        "messageTypes": [{"label": k, "count": v} for k, v in type_counts.most_common()],
        "topContacts": top_contacts,
        "weekdayHourHeatmap": heatmap,
        "dailyTrend": [{"date": d, "count": c} for d, c in sorted(daily_counts.items())[-90:]],
        "topKeywords": [{"word": w, "count": c} for w, c in word_counts.most_common(30)],
    }
