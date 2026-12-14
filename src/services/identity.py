"""Customer sign-in for the demo: first name, last name and mobile number, matched against the policy holder in
mock PAS. On a match the customer acts as that policyholder and their policy (and vehicle) is picked
automatically. No password or OTP: this is a POC with synthetic data.
"""
from __future__ import annotations

import re

from src.adapters import get_pas
from src.core import store
from src.core.normalise import mobile_key
from src.services.common import NotFound, ServiceError


def _name(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip()).casefold()


def split_name(full: str) -> tuple[str, str]:
    """'Ravi Teja Varma' -> ('Ravi Teja', 'Varma'): everything but the last word is the first name."""
    parts = (full or "").split()
    return (" ".join(parts[:-1]), parts[-1]) if len(parts) > 1 else (full or "", "")


def customer_user(policy: dict) -> dict:
    """The demo user for this policyholder, created on first sign-in if the seed data has none."""
    for u in store.list_rows("users"):
        if u.get("role") == "customer" and (u.get("linked") or {}).get("policy_no") == policy["policy_no"]:
            return u
    user = {"id": f"U-{policy['policy_no']}", "name": policy["holder_name"], "role": "customer",
            "title": f"Policyholder ({policy['policy_no']})", "authority_level": None, "authority_limit": None,
            "linked": {"policy_no": policy["policy_no"], "mobile": policy["mobile"]}}
    store.insert_rows("users", [user])
    return user


def sign_in(first_name: str, last_name: str, mobile: str) -> dict:
    """Find the policyholder by mobile and check the name. Returns {user, policy}."""
    if not (first_name or "").strip() or not (last_name or "").strip():
        raise ServiceError("Enter your first name and last name")
    key = mobile_key(mobile)
    if len(key) != 10:
        raise ServiceError("Enter your 10-digit mobile number")
    given = _name(f"{first_name} {last_name}")
    policies = [p for p in get_pas().find_policies(mobile=key) if _name(p["holder_name"]) == given]
    if not policies:
        raise NotFound("No policy found for this name and mobile number. Check the details, or call customer "
                       "service to report the claim.")
    policy = policies[0]
    return {"user": customer_user(policy), "policy": policy}
