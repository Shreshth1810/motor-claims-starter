"""Adapter interfaces. Services depend on these only, so a real PAS, CMS, IIB or bank replaces just the adapter."""
from __future__ import annotations

from abc import ABC, abstractmethod


class PolicyAdmin(ABC):
    """Policy administration system (PAS)."""

    @abstractmethod
    def find_policy(self, *, vehicle_no: str | None = None, mobile: str | None = None,
                    policy_no: str | None = None) -> dict | None:
        """The policy (with its vehicle under 'vehicle') matching one identifier, or None."""

    @abstractmethod
    def find_policies(self, *, vehicle_no: str | None = None, mobile: str | None = None,
                      policy_no: str | None = None) -> list[dict]:
        """Every policy matching the identifier given."""

    @abstractmethod
    def update_ncb(self, policy_no: str, ncb_pct: int) -> dict:
        """Set the NCB carried to renewal; returns the updated policy."""


class ClaimsSystem(ABC):
    """Claims management system (CMS)."""

    @abstractmethod
    def create_claim(self, *, claim_id: str, policy_no: str, vehicle_no: str, claim_type: str,
                     loss_datetime: str) -> str:
        """Create the CMS claim record and return its claim number (MC-YYYY-NNNNNN)."""

    @abstractmethod
    def get_claim(self, claim_no: str) -> dict | None: ...

    @abstractmethod
    def update_status(self, claim_no: str, status: str) -> dict: ...


class InsuranceInformationBureau(ABC):
    """IIB claim history across insurers."""

    @abstractmethod
    def history(self, vehicle_no: str) -> list[dict]:
        """Past claims on the vehicle, newest first."""


class Channels(ABC):
    """Customer messaging (app, SMS, WhatsApp, email)."""

    @abstractmethod
    def send(self, *, claim_id: str, to_name: str, to_mobile: str, channel: str, subject: str,
             body: str) -> dict:
        """Send a message; returns the message record with its id."""

    @abstractmethod
    def messages_for(self, claim_id: str) -> list[dict]: ...


class Bank(ABC):
    """Payment rail."""

    OUTCOMES = ("settled", "pending", "failed", "returned")

    @abstractmethod
    def pay(self, *, claim_id: str, payee_type: str, payee_name: str, account_no: str, ifsc: str,
            amount: float) -> dict:
        """Send a payment. Returns {'txn_ref', 'status', ...}."""

    @abstractmethod
    def get_payment(self, txn_ref: str) -> dict | None: ...
