"""Fixed input and output schemas for the five AI tasks.

Output schemas use only plain typed fields, enums and lists of small objects (no free-form maps), so they can be
passed to Gemini as response_schema. Every output carries confidence (0-1) and reasons.
"""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

ClaimType = Literal["od", "theft", "total_loss", "tp", "pa", "unknown"]


class _Out(BaseModel):
    confidence: float = Field(ge=0, le=1, description="0 to 1")
    reasons: list[str]


class FileRef(BaseModel):
    path: str
    mime_type: str
    ref: Optional[str] = None          # document id or label, stored as the input reference


class NameValue(BaseModel):
    name: str
    value: str


# --- intake_chat ---------------------------------------------------------------------------------

class ChatTurn(BaseModel):
    speaker: Literal["customer", "assistant"]
    text: str


class IntakeChatInput(BaseModel):
    turns: list[ChatTurn]
    channel: Literal["app", "whatsapp", "call", "email"] = "app"
    files: list[FileRef] = []
    known_vehicle_no: Optional[str] = None


class IntakeFields(BaseModel):
    loss_date: Optional[str] = Field(None, description="YYYY-MM-DD")
    loss_time: Optional[str] = Field(None, description="HH:MM, 24h")
    location: Optional[str] = None
    description: Optional[str] = None
    vehicle_no: Optional[str] = None
    driver_name: Optional[str] = None
    driver_is_owner: Optional[bool] = None
    injuries: Optional[bool] = None
    third_party_involved: Optional[bool] = None
    police_informed: Optional[bool] = None


class IntakeChatOutput(_Out):
    reply: str = Field(description="Next message to the customer, in their language")
    language: Literal["en", "hi"]
    extracted: IntakeFields
    suggested_claim_type: ClaimType
    missing_fields: list[str]
    complete: bool


# --- check_document ------------------------------------------------------------------------------

class CheckDocumentInput(BaseModel):
    expected_doc_type: str
    files: list[FileRef]
    policy_vehicle_no: Optional[str] = None
    policy_holder_name: Optional[str] = None
    loss_date: Optional[str] = None


class FieldCheck(BaseModel):
    field: str
    expected: Optional[str] = None
    found: Optional[str] = None
    match: bool


class CheckDocumentOutput(_Out):
    detected_doc_type: str
    matches_expected_type: bool
    readable: bool
    quality_issues: list[str]
    extracted_fields: list[NameValue]
    field_checks: list[FieldCheck]
    verdict: Literal["pass", "fail"]


# --- analyse_damage ------------------------------------------------------------------------------

class AnalyseDamageInput(BaseModel):
    files: list[FileRef]
    vehicle: Optional[str] = Field(None, description="make, model, variant")
    loss_description: Optional[str] = None
    catalogue_parts: list[str] = Field(default_factory=list,
                                       description="part names from the insurer's parts catalogue, to name parts with")


class DamagedPart(BaseModel):
    part: str
    location: str
    severity: Literal["minor", "moderate", "severe"]
    action: Literal["repair", "replace"]
    confidence: float = Field(ge=0, le=1)


class AnalyseDamageOutput(_Out):
    damaged_parts: list[DamagedPart]
    overall_severity: Literal["minor", "moderate", "severe"]
    consistent_with_description: bool
    possible_total_loss: bool
    image_quality_issues: list[str]


# --- score_risk (explains the rules engine's score; never computes it) ---------------------------

class SignalIn(BaseModel):
    id: str
    label: str
    weight: int


class ScoreRiskInput(BaseModel):
    score: int
    band: Literal["low", "medium", "high"]
    contributions: list[SignalIn]
    hard_stops: list[str] = []
    claim_summary: str = ""


class SignalExplanation(BaseModel):
    signal_id: str
    explanation: str


class ScoreRiskOutput(_Out):
    summary: str
    signal_explanations: list[SignalExplanation]
    suggested_checks: list[str]


# --- summarise_admissibility ---------------------------------------------------------------------

class AdmissibilityInput(BaseModel):
    claim_summary: str
    claim_type: ClaimType
    assessed_amount: float
    deductions: list[NameValue] = []          # computed by the rules engine
    policy_clauses: list[NameValue] = []      # clause id -> text
    findings: list[str] = []                  # survey, SIU, legal findings


class AdmissibilityPoint(BaseModel):
    point: str
    clause_ref: Optional[str] = None


class AdmissibilityOutput(_Out):
    summary: str
    recommendation: Literal["admissible", "partly_admissible", "not_admissible", "unclear"]
    points: list[AdmissibilityPoint]
    concerns: list[str]


TASKS: dict[str, dict] = {
    "intake_chat":            {"input": IntakeChatInput,     "output": IntakeChatOutput,     "kind": "intake",       "stage": "FNOL"},
    "check_document":         {"input": CheckDocumentInput,  "output": CheckDocumentOutput,  "kind": "doc_check",    "stage": "Evidence"},
    "analyse_damage":         {"input": AnalyseDamageInput,  "output": AnalyseDamageOutput,  "kind": "damage",       "stage": "Review"},
    "score_risk":             {"input": ScoreRiskInput,      "output": ScoreRiskOutput,      "kind": "risk",         "stage": "Triage"},
    "summarise_admissibility": {"input": AdmissibilityInput, "output": AdmissibilityOutput,  "kind": "adjudication", "stage": "Adjudication"},
}
