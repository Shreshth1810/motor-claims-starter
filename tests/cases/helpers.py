"""Helpers for the end-to-end case tests: a frozen clock, role switching and tiny generated files."""
from __future__ import annotations

import io
from datetime import datetime, time

from PIL import Image

from src.core import timeutil

JPEG = "image/jpeg"


def frozen_now(hour: int = 14, minute: int = 0) -> datetime:
    """Today at a fixed daytime hour (IST), so canned loss times (two hours earlier) are daytime."""
    return datetime.combine(datetime.now(timeutil.IST).date(), time(hour, minute), tzinfo=timeutil.IST)


def tiny_jpeg(colour=(180, 30, 30)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (32, 24), colour).save(buf, "JPEG")
    return buf.getvalue()


def tiny_mp4() -> bytes:
    """Not a real video: the mock provider never decodes it."""
    return b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64


def tiny_png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (32, 24), (40, 60, 160)).save(buf, "PNG")
    return buf.getvalue()


class Session:
    """A TestClient that acts as one role at a time."""

    def __init__(self, client):
        self.c = client

    def as_role(self, role: str, user_id: str | None = None) -> "Session":
        body = {"role": role, **({"user_id": user_id} if user_id else {})}
        r = self.c.post("/api/session/role", json=body)
        assert r.status_code == 200, r.text
        return self

    def post(self, url: str, json: dict | None = None, ok: bool = True, **kw):
        r = self.c.post(url, json=json, **kw)
        if ok:
            assert r.status_code == 200, f"{url}: {r.status_code} {r.text}"
        return r.json() if r.headers.get("content-type", "").startswith("application/json") else r

    def get(self, url: str, ok: bool = True):
        r = self.c.get(url)
        if ok:
            assert r.status_code == 200, f"{url}: {r.status_code} {r.text}"
        return r.json()

    def screens_render(self, claim_id: str, back_to: str, customer_user: str | None = None) -> None:
        """Render every role's screens for this claim (catches template errors), then switch back to `back_to`."""
        pages = {
            "customer": ["/report", "/my-claims", f"/tracker?claim={claim_id}"],
            "claims_ops": ["/queue", "/claims", f"/claims/{claim_id}", "/mock"],
            "garage": ["/jobs", f"/claims/{claim_id}"],
            "finance": ["/payments", "/reconciliation"],
        }
        for role, urls in pages.items():
            self.as_role(role, customer_user if role == "customer" else None)
            for url in urls:
                r = self.c.get(url)
                assert r.status_code == 200, f"{role} {url}: {r.status_code} {r.text[-2000:]}"
        self.as_role(back_to)

    def fnol_documents(self, fnol_id: str | None, video: bool = True) -> str:
        """Upload the RC and DL at FNOL (and a walkaround video as damage media). Returns the FNOL id."""
        files = [("rc", "rc.png", tiny_png(), "image/png"), ("dl", "dl.jpg", tiny_jpeg(), JPEG)]
        if video:
            files.append(("damage_photos", "walkaround.mp4", tiny_mp4(), "video/mp4"))
        for doc_type, name, data, mime in files:
            form = {"doc_type": doc_type, **({"fnol_id": fnol_id} if fnol_id else {})}
            fnol_id = self.upload("/api/fnol/documents", name, data, mime, **form)["fnol_id"]
        return fnol_id

    def verify_documents(self, claim_id: str) -> None:
        """Claims ops accepts every AI document check on the claim."""
        for doc in self.get(f"/api/claims/{claim_id}")["claim"]["documents"]:
            if doc.get("ai_result_id") and not doc.get("decision"):
                self.post(f"/api/ai-results/{doc['ai_result_id']}/decision", {"decision": "accepted"})

    def upload(self, url: str, filename: str, data: bytes, mime: str, **form):
        r = self.c.post(url, data=form, files={"file": (filename, data, mime)})
        assert r.status_code == 200, f"{url}: {r.status_code} {r.text}"
        return r.json()
