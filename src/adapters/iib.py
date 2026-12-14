"""Mock IIB: claim history per vehicle from the iib_history table."""
from __future__ import annotations

from src.adapters.base import InsuranceInformationBureau
from src.core import store
from src.core.normalise import reg_key


class MockIIB(InsuranceInformationBureau):
    def history(self, vehicle_no: str) -> list[dict]:
        rows = store.find_rows("iib_history", vehicle_no=reg_key(vehicle_no))
        return sorted(rows, key=lambda r: r["claim_date"], reverse=True)
