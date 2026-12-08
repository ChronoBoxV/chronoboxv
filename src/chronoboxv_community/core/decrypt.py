"""Pure-Python SQLCipher 4.0 decryptor for local WeChat 4.x SQLite databases.

Strictly local and read-only on source files: source databases are never modified.
Output plaintext SQLite databases are written to a separate output directory.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .database_filters import should_skip_source_database
from .sqlite_diagnostics import collect_sqlite_diagnostics, repair_sqlite_indexes
from .sqlite_wal import merge_wal_snapshot

SQLITE_HEADER = b"SQLite format 3\x00"
PAGE_SIZE = 4096
KEY_SIZE = 32
SALT_SIZE = 16
IV_SIZE = 16
HMAC_SIZE = 64
RESERVE_SIZE = IV_SIZE + HMAC_SIZE


def normalize_hex_key(raw_key: str) -> bytes:
    cleaned = str(raw_key or "").strip().lower()
    if cleaned.startswith("0x"):
        cleaned = cleaned[2:]
    if len(cleaned) != 64:
        raise ValueError("数据库密钥必须是 64 位十六进制字符串（32 字节）。")
    try:
        return bytes.fromhex(cleaned)
    except ValueError as exc:
        raise ValueError("数据库密钥包含非法十六进制字符。") from exc


def _derive_enc_key(key_bytes: bytes, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha512", key_bytes, salt, 256000, dklen=KEY_SIZE)


def _derive_mac_key(enc_key: bytes, salt: bytes) -> bytes:
    mac_salt = bytes(b ^ 0x3A for b in salt)
    return hashlib.pbkdf2_hmac("sha512", enc_key, mac_salt, 2, dklen=KEY_SIZE)


def _compute_page_hmac(mac_key: bytes, page: bytes, page_num: int) -> bytes:
    offset = SALT_SIZE if page_num == 1 else 0
    data_end = PAGE_SIZE - RESERVE_SIZE + IV_SIZE
    mac = hmac.new(mac_key, digestmod=hashlib.sha512)
    mac.update(page[offset:data_end])
    mac.update(page_num.to_bytes(4, "little"))
    return mac.digest()


def _decrypt_page(enc_key: bytes, mac_key: bytes, page: bytes, page_num: int) -> bytes:
    if len(page) != PAGE_SIZE:
        raise ValueError(f"Page {page_num} length mismatch: {len(page)}")
    expected_mac = page[PAGE_SIZE - HMAC_SIZE :]
    actual_mac = _compute_page_hmac(mac_key, page, page_num)
    if not hmac.compare_digest(expected_mac, actual_mac):
        raise ValueError(f"Page {page_num} HMAC verification failed (wrong key or corrupted page).")
    iv = page[PAGE_SIZE - RESERVE_SIZE : PAGE_SIZE - HMAC_SIZE]
    offset = SALT_SIZE if page_num == 1 else 0
    ciphertext = page[offset : PAGE_SIZE - RESERVE_SIZE]
    decryptor = Cipher(algorithms.AES(enc_key), modes.CBC(iv), backend=default_backend()).decryptor()
    plaintext = decryptor.update(ciphertext) + decryptor.finalize()
    if page_num == 1:
        return SQLITE_HEADER + plaintext + (b"\x00" * RESERVE_SIZE)
    return plaintext + (b"\x00" * RESERVE_SIZE)


def decrypt_database_file(src_path: Path, dst_path: Path, key_hex: str) -> dict[str, Any]:
    """Decrypt a single WeChat 4.x SQLCipher4 database file into *dst_path*."""
    src = Path(src_path)
    dst = Path(dst_path)
    if not src.is_file():
        raise FileNotFoundError(f"Database not found: {src}")

    raw_header = src.read_bytes()[:16]
    if raw_header.startswith(SQLITE_HEADER):
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        return {"source": str(src), "output": str(dst), "status": "copied_plaintext", "pages": 0}

    key_bytes = normalize_hex_key(key_hex)
    dst.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="cbv_dec_") as td:
        merged_copy = Path(td) / src.name
        shutil.copy2(src, merged_copy)
        wal_src = Path(str(src) + "-wal")
        if wal_src.is_file():
            try:
                merge_wal_snapshot(merged_copy, wal_src)
            except Exception:
                pass

        data = merged_copy.read_bytes()
        if len(data) < PAGE_SIZE or len(data) % PAGE_SIZE != 0:
            raise ValueError(f"Invalid SQLCipher database size: {len(data)} bytes")

        salt = data[:SALT_SIZE]
        enc_key = _derive_enc_key(key_bytes, salt)
        mac_key = _derive_mac_key(enc_key, salt)
        total_pages = len(data) // PAGE_SIZE

        tmp_out = dst.with_suffix(dst.suffix + ".tmp")
        try:
            with tmp_out.open("wb") as out_fh:
                for page_num in range(1, total_pages + 1):
                    start = (page_num - 1) * PAGE_SIZE
                    page = data[start : start + PAGE_SIZE]
                    out_fh.write(_decrypt_page(enc_key, mac_key, page, page_num))
            try:
                repair_sqlite_indexes(tmp_out)
            except Exception:
                pass
            diag = collect_sqlite_diagnostics(tmp_out)
            os.replace(tmp_out, dst)
            return {
                "source": str(src),
                "output": str(dst),
                "status": "decrypted",
                "pages": total_pages,
                "diagnostics": diag,
            }
        finally:
            if tmp_out.exists():
                try:
                    tmp_out.unlink()
                except OSError:
                    pass


def decrypt_account_directory(
    db_storage_dir: Path,
    output_account_dir: Path,
    key_hex: str,
    *,
    account_name: str = "",
) -> dict[str, Any]:
    """Batch-decrypt all eligible SQLite databases under a WeChat `db_storage` directory."""
    src_root = Path(db_storage_dir)
    if not src_root.is_dir():
        raise FileNotFoundError(f"db_storage directory not found: {src_root}")
    out_root = Path(output_account_dir)
    out_root.mkdir(parents=True, exist_ok=True)

    succeeded: list[dict[str, Any]] = []
    failed: list[dict[str, str]] = []
    skipped: list[str] = []

    for db_file in sorted(src_root.rglob("*.db")):
        if should_skip_source_database(db_file.name):
            skipped.append(db_file.name)
            continue
        target = out_root / db_file.name
        try:
            res = decrypt_database_file(db_file, target, key_hex)
            succeeded.append(res)
        except Exception as exc:
            failed.append({"database": db_file.name, "error": str(exc)})

    meta_path = out_root / "_source.json"
    meta_path.write_text(
        json.dumps(
            {
                "account": account_name or out_root.name,
                "db_storage_path": str(src_root),
                "decrypted_count": len(succeeded),
                "failed_count": len(failed),
                "mode": "community_readonly",
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return {
        "account": account_name or out_root.name,
        "output_dir": str(out_root),
        "decrypted": len(succeeded),
        "failed": failed,
        "skipped": skipped,
    }
