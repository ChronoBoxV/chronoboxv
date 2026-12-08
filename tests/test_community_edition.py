from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import sqlite3
import zipfile

from fastapi.testclient import TestClient
import pytest

from chronoboxv_community import api as community_api
from chronoboxv_community.core.decrypt import normalize_hex_key


def _seed_decrypted_account(root: Path, account: str = "wxid_demo") -> Path:
    acct_dir = root / account
    acct_dir.mkdir(parents=True, exist_ok=True)

    # contact.db
    c = sqlite3.connect(str(acct_dir / "contact.db"))
    c.execute("CREATE TABLE contact (username TEXT PRIMARY KEY, remark TEXT, nick_name TEXT, alias TEXT)")
    c.execute("INSERT INTO contact VALUES ('wxid_alice', '爱丽丝', 'Alice', 'alice_id')")
    c.commit()
    c.close()

    # session.db
    s = sqlite3.connect(str(acct_dir / "session.db"))
    s.execute("CREATE TABLE SessionTable (username TEXT PRIMARY KEY, summary TEXT, sort_timestamp INTEGER, unread_count INTEGER)")
    s.execute("INSERT INTO SessionTable VALUES ('wxid_alice', '周末一起喝咖啡吗', 1735689600, 0)")
    s.commit()
    s.close()

    # message_0.db
    m = sqlite3.connect(str(acct_dir / "message_0.db"))
    m.execute("CREATE TABLE Name2Id (user_name TEXT)")
    m.execute("INSERT INTO Name2Id VALUES (?)", (account,))
    m.execute("INSERT INTO Name2Id VALUES (?)", ("wxid_alice",))
    tbl = "Msg_" + hashlib.md5(b"wxid_alice").hexdigest()
    m.execute(
        f"CREATE TABLE {tbl} (local_id INTEGER PRIMARY KEY, server_id INTEGER, local_type INTEGER, "
        "create_time INTEGER, real_sender_id INTEGER, message_content TEXT)"
    )
    m.executemany(
        f"INSERT INTO {tbl} VALUES (?, ?, ?, ?, ?, ?)",
        [
            (1, 1001, 1, 1735689000, 2, "你好，周末一起喝咖啡吗？"),
            (2, 1002, 1, 1735689600, 1, "好呀，周六下午咖啡馆见！"),
            (3, 1003, 3, 1735689900, 2, "<msg><img /></msg>"),
        ],
    )
    m.commit()
    m.close()

    # sns.db
    sns = sqlite3.connect(str(acct_dir / "sns.db"))
    sns.execute("CREATE TABLE SnsTimeLine (tid INTEGER PRIMARY KEY, user_name TEXT, content TEXT)")
    sns.execute(
        "INSERT INTO SnsTimeLine VALUES (101, 'wxid_alice', '<TimelineObject><createTime>1735689600</createTime><contentDesc>今天天气真好</contentDesc></TimelineObject>')"
    )
    sns.commit()
    sns.close()
    return acct_dir


def test_key_normalization():
    assert len(normalize_hex_key("0x" + "ab" * 32)) == 32
    with pytest.raises(ValueError):
        normalize_hex_key("not-a-valid-key")


def test_community_readonly_api_and_exports(tmp_path: Path, monkeypatch):
    _seed_decrypted_account(tmp_path)
    monkeypatch.setenv("CHRONOBOXV_DATA_DIR", str(tmp_path))
    client = TestClient(community_api.app)

    assert client.get("/api/health").json()["edition"] == "community-readonly"
    assert client.get("/").status_code == 200

    accts = client.get("/api/accounts").json()["accounts"]
    assert len(accts) == 1 and accts[0]["account"] == "wxid_demo"

    sessions = client.get("/api/sessions", params={"account": "wxid_demo"}).json()["sessions"]
    assert len(sessions) == 1 and sessions[0]["displayName"] == "爱丽丝"

    msgs = client.get("/api/messages", params={"account": "wxid_demo", "username": "wxid_alice", "order": "asc"}).json()
    assert msgs["total"] == 3
    assert msgs["messages"][1]["isSent"] is True

    hits = client.get("/api/search", params={"account": "wxid_demo", "q": "咖啡"}).json()
    assert hits["total"] == 2

    sns = client.get("/api/sns/timeline", params={"account": "wxid_demo"}).json()
    assert sns["total"] == 1 and sns["posts"][0]["content"] == "今天天气真好"

    stats = client.get("/api/analytics/overview", params={"account": "wxid_demo"}).json()
    assert stats["totalMessages"] == 3
    assert stats["sentMessages"] == 1 and stats["receivedMessages"] == 2
    assert len(stats["weekdayHourHeatmap"]) == 7

    for fmt in ("html", "json", "csv", "txt", "xlsx"):
        r = client.get(f"/api/export/{fmt}", params={"account": "wxid_demo", "username": "wxid_alice"})
        assert r.status_code == 200 and len(r.content) > 20
        if fmt == "json":
            assert len(json.loads(r.text)["messages"]) == 3
        elif fmt == "xlsx":
            with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
                assert "xl/workbook.xml" in zf.namelist()
