"""Digital review: damage vision on the claim's photos and video, ops corrects the parts list against the parts
catalogue and accepts it, and the claim moves to In assessment when every review route has finished."""
from __future__ import annotations

from src.ai import tasks
from src.ai.schemas import FileRef
from src.core import store
from src.services.common import (
    Actor, Conflict, ServiceError, abs_path, claim_for, decide_ai, event, move, now_iso, parts_by_id, require_role,
    require_status,
)


def _route(claim: dict, route: str) -> dict:
    for r in (claim.get("review") or {}).get("routes", []):
        if r["route"] == route:
            return r
    raise Conflict(f"This claim has no {route} review route")


def catalogue_names() -> list[str]:
    """Names of catalogue parts the AI may use (paint material is a garage line, not visible damage)."""
    return sorted(p["name"] for p in parts_by_id().values() if p["material"] != "paint_material")


def match_part(name: str, catalogue: dict[str, dict]) -> str | None:
    """Suggest a catalogue part id for an AI part name (exact name first, then containment). Ops confirms."""
    wanted = name.strip().lower()
    for pid, p in catalogue.items():
        if p["name"].lower() == wanted:
            return pid
    for pid, p in catalogue.items():
        if wanted in p["name"].lower() or p["name"].lower() in wanted:
            return pid
    return None


def analyse(actor: Actor, claim_id: str) -> dict:
    require_role(actor, "claims_ops")
    claim = claim_for(actor, claim_id)
    require_status(claim, "in_review")
    route = _route(claim, "digital")
    if route["status"] != "open":
        raise Conflict("Digital review is already complete")
    media = [d for d in claim.get("documents", []) if d["doc_type"] == "damage_photos" and d["verdict"] == "pass"]
    if not media:
        raise Conflict("No accepted damage photos or video to analyse")
    v = claim["vehicle"]
    result = tasks.analyse_damage({
        "files": [FileRef(path=str(abs_path(d["path"])), mime_type=d["mime_type"], ref=d["id"]) for d in media],
        "vehicle": f"{v['make']} {v['model']} {v['variant']}",
        "loss_description": claim["loss"]["description"],
        "catalogue_parts": catalogue_names(),
    }, claim_id=claim_id)
    catalogue = parts_by_id()
    suggested = [{"part_id": match_part(p["part"], catalogue), "ai_part": p["part"], "location": p["location"],
                  "severity": p["severity"], "action": p["action"], "confidence": p["confidence"]}
                 for p in result["output"]["damaged_parts"]]
    claim = store.get_claim(claim_id)
    route = _route(claim, "digital")
    route.update(ai_result_id=result["id"], suggested_findings=suggested, analysed_by=actor.name,
                 analysed_at=now_iso())
    store.save_claim(claim)
    event(claim_id, "damage_analysed", actor, {"ai_result_id": result["id"], "parts": len(suggested)})
    return route


def submit_findings(actor: Actor, claim_id: str, findings: list[dict], note: str | None = None) -> dict:
    """Ops accepts the AI parts list or corrects it (an override). Each finding is a catalogue part."""
    require_role(actor, "claims_ops")
    claim = claim_for(actor, claim_id)
    require_status(claim, "in_review")
    route = _route(claim, "digital")
    if not route.get("ai_result_id"):
        raise Conflict("Run the damage analysis first")
    if route["status"] != "open":
        raise Conflict("Digital review is already complete")
    if not findings:
        raise ServiceError("List at least one damaged part")
    catalogue = parts_by_id()
    clean = []
    for f in findings:
        part = catalogue.get(f.get("part_id"))
        if part is None:
            raise ServiceError(f"Unknown catalogue part: {f.get('part_id')}")
        if f.get("action") not in ("repair", "replace"):
            raise ServiceError(f"{part['name']}: action must be repair or replace")
        clean.append({"part_id": part["id"], "part": part["name"], "material": part["material"],
                      "action": f["action"], "severity": f.get("severity") or "moderate"})
    ai_set = {(s["part_id"], s["action"]) for s in route["suggested_findings"]}
    ops_set = {(f["part_id"], f["action"]) for f in clean}
    if ai_set == ops_set and all(s["part_id"] for s in route["suggested_findings"]):
        decision, why = "accepted", note or "Findings accepted as suggested"
    else:
        added = sorted(p for p, _ in ops_set - ai_set)
        removed = sorted(str(p) for p, _ in ai_set - ops_set)
        decision = "overridden"
        why = note or f"Parts list corrected (added/changed: {', '.join(added) or '-'}; removed: {', '.join(removed) or '-'})"
    decide_ai(route["ai_result_id"], decision, actor, why)

    claim = store.get_claim(claim_id)
    route = _route(claim, "digital")
    route.update(status="completed", findings=clean, completed_by=actor.name, completed_at=now_iso(),
                 decision=decision)
    claim["review"]["findings"] = clean
    store.save_claim(claim)
    event(claim_id, "review_route_completed", actor, {"route": "digital", "parts": len(clean)})
    if all(r["status"] == "completed" for r in claim["review"]["routes"]):
        return move(claim_id, "in_assessment", actor, {"review": "all routes completed"})
    return claim
