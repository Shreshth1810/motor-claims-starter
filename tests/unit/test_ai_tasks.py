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


def test_mock_answers_per_example_vehicle():
    """A practice example's car gets its own canned answers; any other car falls back to the shared ones."""
    out_schema = TASKS["intake_chat"]["output"]
    mock = MockProvider()
    imran = mock.generate_json("intake_chat", "", [], out_schema, variant="complete", example="MH43BK7723")
    assert imran["extracted"]["vehicle_no"] == "MH 43 BK 7723" and imran["complete"] is True
    other = mock.generate_json("intake_chat", "", [], out_schema, variant="complete", example="XX00XX0000")
    assert other == mock.generate_json("intake_chat", "", [], out_schema, variant="complete")


def test_every_example_has_canned_answers_that_fit_the_schemas():
    from src.core.config import ROOT
    mock = MockProvider()
    folders = [p for p in (ROOT / "src/ai/mock_outputs/examples").iterdir() if p.is_dir()]
    assert len(folders) >= 4
    for folder in folders:
        for f in folder.glob("*.json"):
            task, _, variant = f.stem.partition("-")
            mock.generate_json(task, "", [], TASKS[task]["output"], variant=variant or None, example=folder.name)


# --- Gemini media handling (offline: a fake client stands in for the SDK's network calls) ---------------

class _FakeFile:
    def __init__(self, name, mime, state):
        self.name, self.uri, self.mime_type, self.state = name, f"https://files.example/{name}", mime, state


class _FakeClient:
    def __init__(self, states=("PROCESSING", "ACTIVE"), answer=None):
        self.states, self.answer = list(states), answer
        self.uploaded, self.deleted, self.contents = [], [], None
        self.files, self.models = self, self                    # client.files.* and client.models.*

    def upload(self, *, file, config):
        f = _FakeFile(f"files/{len(self.uploaded) + 1}", config["mime_type"], self.states[0])
        self.uploaded.append(f.name)
        return f

    def get(self, *, name):
        return _FakeFile(name, "video/mp4", self.states[-1])

    def delete(self, *, name):
        self.deleted.append(name)

    def generate_content(self, *, model, contents, config):
        self.contents = contents
        return type("R", (), {"text": self.answer, "candidates": []})()


def _gemini(client, inline_mb):
    import json as _json
    p = GeminiProvider.__new__(GeminiProvider)
    p.model, p.temperature, p.max_output_tokens, p._secret = "test-model", 0.2, 512, "secret-key"
    p._configure_media({"inline_limit_mb": inline_mb, "file_poll_s": 0, "file_ready_timeout_s": 5})
    p._client = client
    if client.answer is None:
        from src.ai.provider import MOCK_DIR, fill_placeholders
        client.answer = fill_placeholders((MOCK_DIR / "analyse_damage.json").read_text(encoding="utf-8"))
    return p


def _media_parts(tmp_path):
    from src.ai.provider import Part
    photo, video = tmp_path / "front.jpg", tmp_path / "walk.mp4"
    photo.write_bytes(b"\xff\xd8" + b"0" * 2000)
    video.write_bytes(b"\x00" * 6000)
    return [Part.of_text("look at these"), Part.of_file(photo, "image/jpeg"), Part.of_file(video, "video/mp4")]


def test_gemini_small_media_goes_inline(tmp_path):
    client = _FakeClient()
    out = _gemini(client, inline_mb=1).generate_json("analyse_damage", "prompt", _media_parts(tmp_path),
                                                     TASKS["analyse_damage"]["output"])
    assert out["damaged_parts"] and client.uploaded == []
    assert sum(1 for c in client.contents if c.inline_data is not None) == 2


def test_gemini_large_media_uses_files_api_and_cleans_up(tmp_path):
    client = _FakeClient(states=("PROCESSING", "ACTIVE"))
    out = _gemini(client, inline_mb=0.001).generate_json("analyse_damage", "prompt", _media_parts(tmp_path),
                                                         TASKS["analyse_damage"]["output"])
    assert out["damaged_parts"]
    assert client.uploaded == ["files/1", "files/2"] and client.deleted == client.uploaded
    uris = [c.file_data.file_uri for c in client.contents if c.file_data is not None]
    assert uris == ["https://files.example/files/1", "https://files.example/files/2"]
    assert all(c.inline_data is None for c in client.contents)


def test_gemini_failed_upload_stops_and_still_cleans_up(tmp_path):
    client = _FakeClient(states=("PROCESSING", "FAILED"))
    with pytest.raises(ProviderError, match="could not process"):
        _gemini(client, inline_mb=0.001).generate_json("analyse_damage", "prompt", _media_parts(tmp_path),
                                                       TASKS["analyse_damage"]["output"])
    assert client.deleted == client.uploaded == ["files/1"]


def test_gemini_errors_from_the_call_hide_the_key(tmp_path):
    client = _FakeClient()

    def boom(**kw):
        raise RuntimeError("bad request with key secret-key")
    client.generate_content = boom
    with pytest.raises(ProviderError) as exc:
        _gemini(client, inline_mb=1).generate_json("analyse_damage", "prompt", _media_parts(tmp_path),
                                                   TASKS["analyse_damage"]["output"])
    assert "secret-key" not in str(exc.value)
