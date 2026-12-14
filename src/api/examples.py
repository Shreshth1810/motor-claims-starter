"""Case 1 practice claims (data/samples/examples.yaml): read for the landing page, the report page hint and the
garage's estimate hint. Presentation only; the claim journey itself is the same for every example."""
from __future__ import annotations

from functools import lru_cache

import yaml

from src.core import store
from src.core.config import ROOT
from src.core.normalise import reg_key
from src.core.workflow import get_workflow

EXAMPLES_FILE = ROOT / "data" / "samples" / "examples.yaml"


@lru_cache(maxsize=1)
def _load() -> tuple[dict, ...]:
    data = yaml.safe_load(EXAMPLES_FILE.read_text(encoding="utf-8")) if EXAMPLES_FILE.exists() else {}
    return tuple(data.get("examples") or [])


def _lines(ex: dict) -> list[str]:
    """The estimate as readable lines: 'Rear bumper x 1', 'Labour: Boot lid fitting, 2 h'."""
    parts = {p["id"]: p["name"] for p in store.list_rows("parts_catalogue")}
    out = []
    for line in ex.get("estimate") or []:
        if line["kind"] == "labour":
            out.append(f"Labour: {line['description']}, {line['hours']:g} h")
        else:
            out.append(f"{parts.get(line['part_id'], line['part_id'])} x {line.get('qty', 1):g}")
    return out


def _view(ex: dict) -> dict:
    folder = "case01" if ex["user_id"] == "U-CUST" else ex["id"]
    return {**ex, "first_name": ex["customer"].split(" ")[0], "estimate_lines": _lines(ex),
            "samples_folder": f"data/samples/{folder}"}


def with_status() -> list[dict]:
    """Every example, with the customer's latest claim (if any) and its status."""
    wf = get_workflow()
    claims = store.list_claims()
    out = []
    for ex in _load():
        mine = [c for c in claims if reg_key((c.get("vehicle") or {}).get("reg_no", "")) == reg_key(ex["vehicle_no"])]
        latest = max(mine, key=lambda c: c["updated_at"]) if mine else None
        out.append({**_view(ex), "claim": {"id": latest["id"], "ref": latest.get("claim_no") or latest["id"],
                                           "status_label": wf.label(latest["status"])} if latest else None})
    return out


def for_user(user_id: str | None) -> dict | None:
    ex = next((e for e in _load() if e["user_id"] == user_id), None)
    return _view(ex) if ex else None


def for_claim(claim: dict | None) -> dict | None:
    if not claim or not claim.get("vehicle"):
        return None
    key = reg_key(claim["vehicle"]["reg_no"])
    ex = next((e for e in _load() if reg_key(e["vehicle_no"]) == key), None)
    return _view(ex) if ex else None
