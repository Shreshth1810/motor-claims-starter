"""Mock PAS backed by the policies and vehicles tables."""
from __future__ import annotations

from src.adapters.base import PolicyAdmin
from src.core import store, timeutil
from src.core.config import rules_config
from src.core.normalise import mobile_key, reg_key


class AdapterError(ValueError):
    pass


class MockPAS(PolicyAdmin):
    def _with_vehicle(self, policy: dict) -> dict:
        return {**policy, "vehicle": store.get_row("vehicles", policy["vehicle_no"])}

    def find_policies(self, *, vehicle_no=None, mobile=None, policy_no=None) -> list[dict]:
        given = [x for x in (vehicle_no, mobile, policy_no) if x]
        if len(given) != 1:
            raise AdapterError("Give exactly one of vehicle_no, mobile or policy_no")
        if policy_no:
            rows = store.find_rows("policies", id=policy_no.strip().upper())
        elif vehicle_no:
            rows = store.find_rows("policies", vehicle_no=reg_key(vehicle_no))
        else:
            rows = store.find_rows("policies", mobile=mobile_key(mobile))
        return [self._with_vehicle(p) for p in rows]

    def find_policy(self, *, vehicle_no=None, mobile=None, policy_no=None) -> dict | None:
        rows = self.find_policies(vehicle_no=vehicle_no, mobile=mobile, policy_no=policy_no)
        return rows[0] if rows else None

    def update_ncb(self, policy_no: str, ncb_pct: int) -> dict:
        if ncb_pct not in rules_config()["ncb"]["slabs"]:
            raise AdapterError(f"{ncb_pct}% is not an NCB slab")
        policy = store.get_row("policies", policy_no)
        if policy is None:
            raise AdapterError(f"Policy {policy_no} not found")
        history = policy.get("ncb_history", [])
        history.append({"from": policy.get("renewal_ncb_pct", policy["ncb_pct"]), "to": ncb_pct, "at": timeutil.now_iso()})
        policy.update(renewal_ncb_pct=ncb_pct, ncb_history=history)
        store.update_row("policies", policy)
        return self._with_vehicle(policy)
