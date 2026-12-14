"""Start the Motor Claims POC: python run.py  ->  http://localhost:8000"""
import sqlite3

import uvicorn

from src.core.config import db_path, settings


def needs_seed() -> bool:
    """True when the database has never been seeded: no file, no tables, or no users. A database that
    already holds data is never touched (use python scripts/seed.py to reset it on purpose)."""
    path = db_path()
    if not path.exists():
        return True
    try:
        with sqlite3.connect(path) as conn:
            row = conn.execute("SELECT COUNT(*) FROM users").fetchone()
    except sqlite3.Error:
        return True
    return not row or row[0] == 0


if __name__ == "__main__":
    if needs_seed():
        from src.core.seeding import load_all
        load_all()
        print(f"First start: database created and seeded at {db_path()}")
    cfg = settings()
    print(f"{cfg['app_name']} on http://localhost:{cfg['port']}")
    uvicorn.run("src.api.app:app", host=cfg["host"], port=cfg["port"])
