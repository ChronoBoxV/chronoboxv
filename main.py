"""Launch ChronoBoxV Community Edition (local-only read-only analyzer)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

import uvicorn


def main() -> None:
    host = os.environ.get("CHRONOBOXV_HOST", "127.0.0.1")
    port = int(os.environ.get("CHRONOBOXV_PORT", "10392"))
    print(f"ChronoBoxV Community Edition running at http://{host}:{port}")
    uvicorn.run("chronoboxv_community.api:app", host=host, port=port)


if __name__ == "__main__":
    main()
