"""Adapter factories. Services call these and depend only on the interfaces in base.py; swapping a mock for a
real system means changing the class returned here."""
from src.adapters.bank import MockBank
from src.adapters.base import Bank, Channels, ClaimsSystem, InsuranceInformationBureau, PolicyAdmin
from src.adapters.channels import MockChannels
from src.adapters.cms import MockCMS
from src.adapters.iib import MockIIB
from src.adapters.pas import AdapterError, MockPAS


def get_pas() -> PolicyAdmin:
    return MockPAS()


def get_cms() -> ClaimsSystem:
    return MockCMS()


def get_iib() -> InsuranceInformationBureau:
    return MockIIB()


def get_bank() -> Bank:
    return MockBank()


def get_channels() -> Channels:
    return MockChannels()


__all__ = ["AdapterError", "get_pas", "get_cms", "get_iib", "get_bank", "get_channels",
           "PolicyAdmin", "ClaimsSystem", "InsuranceInformationBureau", "Bank", "Channels"]
