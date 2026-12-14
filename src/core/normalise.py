"""Normalisers for lookup keys, shared by the seed loader and the mock adapters."""
import re


def reg_key(vehicle_no: str) -> str:
    """'MH 02 dn-4521' -> 'MH02DN4521'."""
    return re.sub(r"[^A-Z0-9]", "", (vehicle_no or "").upper())


def mobile_key(mobile: str) -> str:
    """Last 10 digits: '+91 98765 01001' -> '9876501001'."""
    digits = re.sub(r"\D", "", mobile or "")
    return digits[-10:]
