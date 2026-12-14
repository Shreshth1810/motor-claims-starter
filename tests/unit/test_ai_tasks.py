"""AI tasks end to end on the mock provider: output schemas, stored AIResult rows, and accept/override."""
import pytest

from src.ai import tasks
from src.ai.provider import GeminiProvider, MockProvider, ProviderError, get_provider
from src.ai.schemas import TASKS
from src.core import store
from src.core.rules import risk_score
from src.core.workflow import get_workflow


def _inputs(tmp_path):
    photo = tmp_path / "bumper.jpg"
    photo.write_bytes(b"\xff\xd8\xff fake jpeg bytes")
    return {
        "intake_chat": {"turns": [{"speaker": "customer", "text": "Someone hit my Swift at a signal in Andheri"}]},
        "check_document": {"expected_doc_type": "rc", "policy_vehicle_no": "MH 02 DN 4521",
                           "policy_holder_name": "Rohan Mehta",
                           "files": [{"path": str(photo), "mime_type": "image/jpeg", "ref": "DOC-1"}]},
        "analyse_damage": {"vehicle": "Maruti Suzuki Swift VXi", "loss_description": "Frontal collision",
                           "files": [{"path": str(photo), "mime_type": "image/jpeg", "ref": "DOC-2"}]},
        "score_risk": {"score": 0, "band": "low", "contributions": []},
        "summarise_admissibility": {"claim_summary": "OD, bumper", "claim_type": "od", "assessed_amount": 23500,
                                    "deductions": [{"name": "standard_deductible", "value": "1000"}]},
    }


def test_active_provider_is_mock_in_tests():
    assert isinstance(get_provider(), MockProvider)


@pytest.mark.parametrize("task", list(TASKS))
def test_task_output_matches_schema_and_is_stored(tmp_path, task):
    result = getattr(tasks, task)(_inputs(tmp_path)[task], claim_id="INT-TEST")
    TASKS[task]["output"].model_validate(result["output"])       # schema holds
    assert result["model"] == "mock:mock-canned-v1"
    assert result["kind"] == TASKS[task]["kind"]
    assert 0 <= result["confidence"] <= 1
    assert result["reasons"]
    assert result["decision"] is None                            # a person must decide
    stored = store.get_ai_result(result["id"])
    assert stored["output"] == result["output"]
    assert stored["input_refs"]["input"]


def test_file_refs_are_stored_not_bytes(tmp_path):
    result = tasks.check_document(_inputs(tmp_path)["check_document"])
    assert result["input_refs"]["files"] == ["DOC-1"]


def test_score_risk_keeps_rules_engine_score(tmp_path):
    scored = risk_score(["duplicate_photo", "early_loss"])
    result = tasks.score_risk({"score": scored["score"], "band": scored["band"],
                               "contributions": scored["contributions"]})
    assert result["output"]["score"] == 65
    assert result["output"]["band"] == "high"
    assert result["output"]["score_source"] == "rules_engine"


def test_bad_input_is_refused():
    with pytest.raises(Exception):
        tasks.score_risk({"score": 10, "band": "purple", "contributions": []})


def test_accept_and_override_write_timeline_events(tmp_path):
    claim = get_workflow().open_claim({"claim_type": "od"}, "customer", "Rohan Mehta")
    result = tasks.analyse_damage(_inputs(tmp_path)["analyse_damage"], claim_id=claim["id"])
    decided = tasks.record_decision(result["id"], "overridden", "claims_ops", "Rahul Verma", "Bonnet is fine")
    assert decided["decision"] == "overridden"
    assert decided["decided_by"] == "Rahul Verma"
    ev = store.list_events(claim["id"])[-1]
    assert ev["kind"] == "ai_overridden"
    assert ev["detail"]["ai_result_id"] == result["id"]
    assert store.get_claim(claim["id"])["status"] == "intimated"      # AI never moves the claim
    with pytest.raises(store.StoreError):
        tasks.record_decision(result["id"], "accepted", "claims_ops", "Rahul Verma")


def test_gemini_without_model_stops_with_clear_message(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-not-a-real-key")
    monkeypatch.setenv("GEMINI_MODEL", "")
    with pytest.raises(ProviderError, match="GEMINI_MODEL"):
        GeminiProvider({"model": "", "api_key_env": "GEMINI_API_KEY"})


def test_gemini_errors_never_contain_the_key(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-secret-123")
    provider = GeminiProvider({"model": "some-model", "api_key_env": "GEMINI_API_KEY"})   # no network call
    assert provider._safe("401 for key dummy-secret-123") == "401 for key ***"


def test_gemini_without_key_stops_with_clear_message(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "")
    with pytest.raises(ProviderError, match="GEMINI_API_KEY"):
        GeminiProvider({"model": "some-model", "api_key_env": "GEMINI_API_KEY"})


def test_mock_placeholders_follow_the_clock(monkeypatch):
    from datetime import datetime, timedelta
    from src.ai.provider import fill_placeholders
    from src.core import timeutil
    fixed = datetime(2026, 12, 14, 14, 30, tzinfo=timeutil.IST)
    monkeypatch.setattr(timeutil, "now", lambda: fixed)
    assert fill_placeholders("{{loss_date}} {{loss_time}}") == "2026-12-14 12:30"
    assert fill_placeholders("{{date+10}}|{{date-14}}") == "2026-12-24|2026-11-30"
    early = datetime(2026, 12, 14, 1, 0, tzinfo=timeutil.IST)
    monkeypatch.setattr(timeutil, "now", lambda: early)
    assert fill_placeholders("{{loss_date}} {{loss_time}}") == "2026-12-13 23:00"
    assert fill_placeholders("no placeholders") == "no placeholders"


def test_mock_variant_and_fallback():
    out_schema = TASKS["intake_chat"]["output"]
    mock = MockProvider()
    turn1 = mock.generate_json("intake_chat", "", [], out_schema, variant="turn1")
    complete = mock.generate_json("intake_chat", "", [], out_schema, variant="complete")
    assert turn1["complete"] is False and complete["complete"] is True
    fallback = mock.generate_json("intake_chat", "", [], out_schema, variant="no-such-variant")
    assert fallback == mock.generate_json("intake_chat", "", [], out_schema)
    with pytest.raises(ProviderError):
        mock.generate_json("no_such_task", "", [], out_schema)
