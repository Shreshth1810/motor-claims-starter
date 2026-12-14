"""Mock CMS: keeps claim records in cms_claims and issues claim numbers MC-<year>-<6-digit seq>."""
from __future__ import annotations

from src.adapters.base import ClaimsSystem
from src.adapters.pas import AdapterError
from src.core import store, timeutil
from src.core.config import settings
from src.core.normalise import reg_key


class MockCMS(ClaimsSystem):
    def create_claim(self, *, claim_id, policy_no, vehicle_no, claim_type, loss_datetime) -> str:
        existing = store.find_rows("cms_claims", claim_id=claim_id)
        if existing:
            return existing[0]["claim_no"]          # idempotent per claim
        year = timeutil.now().year
        seq = store.next_sequence(f"cms_seq_{year}")
        claim_no = f"{settings()['claim_no_prefix']}-{year}-{seq:06d}"
        store.insert_rows("cms_claims", [{
            "id": claim_no, "claim_no": claim_no, "claim_id": claim_id, "policy_no": policy_no,
            "vehicle_no": reg_key(vehicle_no), "claim_type": claim_type, "loss_datetime": loss_datetime,
            "status": "open", "created_at": timeutil.now_iso(),
        }])
        return claim_no

    def get_claim(self, claim_no: str) -> dict | None:
        return store.get_row("cms_claims", claim_no)

    def update_status(self, claim_no: str, status: str) -> dict:
        row = self.get_claim(claim_no)
        if row is None:
            raise AdapterError(f"CMS claim {claim_no} not found")
        row.update(status=status, updated_at=timeutil.now_iso())
        return store.update_row("cms_claims", row)
