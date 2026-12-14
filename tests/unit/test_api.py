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
    assert "Imran Qureshi" in client.get("/report").text and 'id="person-picker"' in client.get("/report").text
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
