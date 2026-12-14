"""Seed loader: drops every table and reloads the synthetic data in data/seed/.

Dates in the seed files are offsets in days from the run date, so policies stay in force (or lapsed, or
12 days old) whenever the demo runs.
"""
from __future__ import annotations

import json
from datetime import timedelta

from src.core import store, timeutil
from src.core.config import ROOT
from src.core.normalise import mobile_key, reg_key

SEED_DIR = ROOT / "data" / "seed"


def _load(name: str):
    return json.loads((SEED_DIR / name).read_text(encoding="utf-8"))


def _date(offset_days: int) -> str:
    return (timeutil.today() + timedelta(days=offset_days)).isoformat()


def build_rows() -> dict[str, list[dict]]:
    vehicles = []
    for v in _load("vehicles.json"):
        v = dict(v)
        reg_date = timeutil.today() + timedelta(days=v.pop("registration_offset_days"))
        v.update(id=reg_key(v["reg_no"]), registration_date=reg_date.isoformat(), year=reg_date.year)
        vehicles.append(v)
    by_reg = {v["id"]: v for v in vehicles}

    policies = []
    for p in _load("policies.json"):
        p = dict(p)
        key = reg_key(p["vehicle_no"])
        if key not in by_reg:
            raise ValueError(f"Policy {p['policy_no']} names unknown vehicle {p['vehicle_no']}")
        start = p.pop("start_offset_days")
        term = p.pop("term_days")
        p.update(
            id=p["policy_no"], vehicle_no=key, vehicle_no_display=p["vehicle_no"], mobile=mobile_key(p["mobile"]),
            start_date=_date(start), end_date=_date(start + term - 1), product="Private Car Package Policy",
        )
        policies.append(p)

    iib = []
    for i, h in enumerate(_load("iib_history.json"), start=1):
        h = dict(h)
        h.update(id=f"IIB-{i:04d}", vehicle_no=reg_key(h["vehicle_no"]), vehicle_no_display=h["vehicle_no"],
                 claim_date=_date(h.pop("claim_offset_days")))
        iib.append(h)

    surveyors = []
    for s in _load("surveyors.json"):
        s = dict(s)
        s["licence_expiry"] = _date(s.pop("licence_expiry_offset_days"))
        surveyors.append(s)

    parts_doc = _load("parts.json")
    mult = parts_doc["segment_multipliers"]
    parts = [{**p, "price_by_segment": {seg: round(p["price"] * m) for seg, m in mult.items()}}
             for p in parts_doc["parts"]]

    return {
        "vehicles": vehicles,
        "policies": policies,
        "iib_history": iib,
        "surveyors": surveyors,
        "garages": _load("garages.json"),
        "parts_catalogue": parts,
        "users": _load("users.json"),
    }


def load_all() -> dict[str, int]:
    """Drop and recreate every table, then load the seed data. Returns row counts per table."""
    rows = build_rows()
    store.reset_db()
    with store.connect() as conn:
        for table, items in rows.items():
            store.insert_rows(table, items, conn=conn)
        store.set_setting("bank_next_outcome", "settled", conn=conn)
        store.set_setting("seeded_on", timeutil.now_iso(), conn=conn)
    return {table: len(items) for table, items in rows.items()}
