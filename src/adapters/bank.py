"""Mock bank. Payments settle by default; the mock console can force the next one to be pending, failed or
returned. A forced outcome applies to one payment, then the bank goes back to settling."""
from __future__ import annotations

from src.adapters.base import Bank
from src.adapters.pas import AdapterError
from src.core import store, timeutil

_FAILURE_REASONS = {
    "failed": "Beneficiary account details invalid (mock)",
    "returned": "Credit returned by beneficiary bank: account closed (mock)",
    "pending": "Awaiting confirmation from beneficiary bank (mock)",
}


class MockBank(Bank):
    def next_outcome(self) -> str:
        return store.get_setting("bank_next_outcome", "settled")

    def set_next_outcome(self, outcome: str) -> None:
        if outcome not in self.OUTCOMES:
            raise AdapterError(f"Outcome must be one of {', '.join(self.OUTCOMES)}")
        store.set_setting("bank_next_outcome", outcome)

    def pay(self, *, claim_id, payee_type, payee_name, account_no, ifsc, amount) -> dict:
        if amount <= 0:
            raise AdapterError("Amount must be positive")
        outcome = self.next_outcome()
        seq = store.next_sequence("bank_txn_seq")
        txn_ref = f"MBK{timeutil.now():%Y%m%d}{seq:06d}"
        payment = {
            "id": txn_ref, "txn_ref": txn_ref, "claim_id": claim_id, "payee_type": payee_type,
            "payee_name": payee_name, "account_no": account_no, "ifsc": ifsc, "amount": round(float(amount), 2),
            "status": outcome, "reason": _FAILURE_REASONS.get(outcome), "issued_at": timeutil.now_iso(),
            "settled_at": timeutil.now_iso() if outcome == "settled" else None,
        }
        store.insert_rows("payments_bank", [payment])
        if outcome != "settled":
            store.set_setting("bank_next_outcome", "settled")   # one-shot
        return payment

    def get_payment(self, txn_ref: str) -> dict | None:
        return store.get_row("payments_bank", txn_ref)

    def list_payments(self) -> list[dict]:
        return store.list_rows("payments_bank")
