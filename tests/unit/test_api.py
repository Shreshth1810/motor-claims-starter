"""UI shell and API smoke tests: role picker, per-role nav, page access and the mock console."""
import pytest
from fastapi.testclient import TestClient

from src.api.app import app
from src.api.deps import format_inr
from src.core.workflow import get_workflow


@pytest.fixture
def client(seeded):
    with TestClient(app) as c:
        yield c


def _as(client, role):
    r = client.post("/api/session/role", json={"role": role})
    assert r.status_code == 200
    return r.json()


@pytest.mark.parametrize("role", list(get_workflow().roles))
def test_every_role_gets_its_own_nav(client, role):
    home = _as(client, role)["home"]
    page = client.get(home)
    assert page.status_code == 200
    for item in get_workflow().roles[role]["nav"]:
        assert f'href="{item["path"]}"' in page.text
        assert client.get(item["path"]).status_code == 200


def test_navs_differ_between_roles():
    navs = {r: tuple(i["label"] for i in v["nav"]) for r, v in get_workflow().roles.items()}
    assert len(set(navs.values())) == len(navs)


def test_customer_cannot_open_internal_pages(client):
    _as(client, "customer")
    assert client.get("/claims").status_code == 403
    assert client.get("/mock").status_code == 403
    assert client.get("/api/claims").status_code == 403


def test_unknown_role_refused(client):
    assert client.post("/api/session/role", json={"role": "ceo"}).status_code == 400


def test_mock_console_shows_seed_data(client):
    _as(client, "claims_ops")
    page = client.get("/mock")
    assert page.status_code == 200
    for text in ("PCP-2611001", "MH 02 DN 4521", "Speedline Motors", "Sai Ram Motor Garage", "SLA-MUM-098877",
                 "expired", "lapsed", "Repeat claims"):
        assert text in page.text
    assert len(client.get("/api/mock/policies").json()) == 25


def test_bank_outcome_forced_by_ops_only(client):
    _as(client, "finance")
    assert client.post("/api/mock/bank/next-outcome", json={"outcome": "failed"}).status_code == 403
    _as(client, "claims_ops")
    assert client.post("/api/mock/bank/next-outcome", json={"outcome": "failed"}).json() == {"outcome": "failed"}
    assert client.get("/api/mock/bank/next-outcome").json() == {"outcome": "failed"}
    assert client.post("/api/mock/bank/next-outcome", json={"outcome": "lost"}).status_code == 400


def test_workspace_preview_and_real_claim(client):
    _as(client, "claims_ops")
    page = client.get("/claims/preview")
    assert page.status_code == 200
    assert page.text.count('class="step ') == 10
    assert "Timeline &amp; audit" in page.text
    assert "Move to Registered" in page.text
    claim = get_workflow().open_claim({"claim_type": "od"}, "customer", "Rohan Mehta")
    page = client.get(f"/claims/{claim['id']}")
    assert page.status_code == 200 and "created" in page.text
    detail = client.get(f"/api/claims/{claim['id']}").json()
    assert detail["allowed_actions"] == ["registered"]
    assert client.get("/claims/INT-NOPE").status_code == 404


def test_format_inr():
    assert format_inr(1250000) == "₹12,50,000"
    assert format_inr(600) == "₹600"
    assert format_inr(None) == "-"


def test_person_picker_switches_customer_and_refuses_a_user_of_another_role(client):
    me = client.post("/api/session/role", json={"role": "customer", "user_id": "U-CUST-02"}).json()
    assert me["user"]["name"] == "Imran Qureshi"
    session = client.get("/api/session").json()
    assert session["user"]["id"] == "U-CUST-02" and len(session["users"]) >= 5
    report = client.get("/report").text
    assert "Imran Qureshi" in report and 'href="/sign-in"' in report      # customers switch by signing in
    _as(client, "claims_ops")
    assert 'id="person-picker"' in client.get("/queue").text              # internal roles keep the picker
    client.post("/api/session/role", json={"role": "customer", "user_id": "U-CUST-02"})
    assert client.post("/api/session/role", json={"role": "customer", "user_id": "U-OPS"}).status_code == 400
    # The guide talks to Imran about his own report, not another customer's claim.
    report = client.get("/report").text
    assert "Switch to Rohan" not in report and "You are here" in report
    # Switching role without a person goes back to that role's default person.
    assert _as(client, "customer")["user"]["id"] == "U-CUST"


def test_landing_lists_the_practice_claims(client):
    page = client.get("/").text
    assert "Practice claims" in page
    for name in ("Rohan", "Imran", "Zoya", "Meera", "Farhan"):
        assert f"Report as {name}" in page


def test_run_seeds_an_empty_database_only(db):
    import run
    from src.core import store
    from src.core.config import db_path
    from src.core.seeding import load_all
    path = db_path()
    if path.exists():
        path.unlink()
    assert run.needs_seed() is True
    store.init_db()                                   # tables but no data
    assert run.needs_seed() is True
    load_all()
    assert run.needs_seed() is False


def test_landing_page_lists_roles_and_the_next_step(client):
    page = client.get("/")
    assert page.status_code == 200
    assert page.text.count('<button type="button" class="role-card') == 8
    assert "Who are you acting as?" in page.text
    assert "Next step" in page.text and 'data-role="customer"' in page.text   # no claims yet: report one
    for path in ("/queue", "/claims"):
        _as(client, "claims_ops")
        assert 'id="guide"' in client.get(path).text


def test_claims_ops_can_remove_a_practice_claim_from_every_list(client):
    from src.core import store
    _as(client, "customer")
    r1 = client.post("/api/fnol/chat", json={"turns": [{"speaker": "customer", "text": "x"}]}).json()
    r2 = client.post("/api/fnol/chat", json={"fnol_id": r1["fnol_id"], "turns": [
        {"speaker": "customer", "text": "a"}, {"speaker": "customer", "text": "b"}]}).json()
    from tests.cases.helpers import Session
    Session(client).fnol_documents(r1["fnol_id"])
    claim = client.post("/api/fnol/confirm", json={"fnol_id": r1["fnol_id"], "garage_id": "G-01",
                        "ai_result_ids": [r1["result"]["id"], r2["result"]["id"]],
                        "fields": r2["result"]["output"]["extracted"]}).json()
    cid = claim["id"]
    assert client.post(f"/api/claims/{cid}/remove").status_code == 403          # customers cannot remove
    _as(client, "claims_ops")
    Session(client).verify_documents(cid)
    assert client.post(f"/api/claims/{cid}/register", json={"by": "vehicle_no"}).status_code == 200
    page = client.get("/remove-claims").text
    assert 'href="/remove-claims"' in page and f'data-id="{cid}"' in page
    assert cid in client.get("/queue").text
    events_before = len(store.list_events(cid))
    assert client.post(f"/api/claims/{cid}/remove").json()["removed"] == cid
    for path in ("/queue", "/claims", "/remove-claims"):
        assert cid not in client.get(path).text
    # Nothing is deleted: the claim, its status and its audit trail stay, with one more event.
    kept = store.get_claim(cid)
    assert kept["status"] == "evidence_pending" and kept["removed"]["by"] == "Rahul Verma"
    assert len(store.list_events(cid)) == events_before + 1
    assert store.list_claims(include_removed=True)[0]["id"] == cid
    assert client.post(f"/api/claims/{cid}/remove").status_code == 409
    _as(client, "customer")
    assert client.get("/api/my/claims").json() == []
    _as(client, "finance")
    assert 'href="/remove-claims"' not in client.get("/payments").text


def test_customer_signs_in_with_name_and_mobile(client):
    r = client.post("/api/session/customer", json={"first_name": "  IMRAN ", "last_name": "qureshi",
                                                    "mobile": "+91 98765-01019"})
    assert r.status_code == 200, r.text
    assert r.json()["user"]["id"] == "U-CUST-02" and r.json()["policy"]["vehicle_no"] == "MH 43 BK 7723"
    assert client.get("/api/session").json()["user"]["id"] == "U-CUST-02"
    assert "MH 43 BK 7723" in client.get("/report").text
    # A three-word name: everything but the last word is the first name.
    r = client.post("/api/session/customer", json={"first_name": "Ravi Teja", "last_name": "Varma", "mobile": "9876501016"})
    assert r.status_code == 200 and r.json()["policy"]["policy_no"] == "PCP-2611016"
    assert r.json()["user"]["id"] == "U-PCP-2611016"                    # a policyholder with no demo user gets one
    again = client.post("/api/session/customer", json={"first_name": "ravi teja", "last_name": "VARMA", "mobile": "9876501016"})
    assert again.json()["user"]["id"] == "U-PCP-2611016"


def test_sign_in_refuses_a_wrong_name_or_mobile(client):
    wrong_name = client.post("/api/session/customer", json={"first_name": "Rohan", "last_name": "Sharma", "mobile": "9876501001"})
    assert wrong_name.status_code == 404 and "No policy found" in wrong_name.text
    wrong_mobile = client.post("/api/session/customer", json={"first_name": "Rohan", "last_name": "Mehta", "mobile": "9876509999"})
    assert wrong_mobile.status_code == 404
    assert client.post("/api/session/customer", json={"first_name": "Rohan", "last_name": "Mehta", "mobile": "123"}).status_code == 400


def test_sign_in_page_opens_from_any_role_and_prefills_a_practice_customer(client):
    _as(client, "claims_ops")
    page = client.get("/sign-in?as=U-CUST-03")
    assert page.status_code == 200 and 'value="Zoya"' in page.text and 'value="9876501014"' in page.text
    assert _as(client, "customer")["home"] == "/sign-in"                 # the role picker leads to sign-in
    assert client.post("/api/session/role", json={"role": "customer", "user_id": "U-CUST-02"}).json()["home"] != "/sign-in"
