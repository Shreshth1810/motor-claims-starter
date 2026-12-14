"""Reset the database and load the synthetic seed data: python scripts/seed.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core.config import db_path  # noqa: E402
from src.core.seeding import load_all  # noqa: E402


def main() -> None:
    counts = load_all()
    print(f"Database reset and seeded: {db_path()}")
    for table, n in counts.items():
        print(f"  {table:<16} {n}")


if __name__ == "__main__":
    main()
