"""Generate the fictional RC and driving licence images for the Case 1 practice claims.

Both are drawn with Pillow from the synthetic seed data, carry a large SPECIMEN watermark and are not
copies of any real document layout. Damage photos and the walkaround video are supplied by the user.

    python scripts/make_samples.py
"""
from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

import yaml
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "data" / "samples"
SEED = ROOT / "data" / "seed"
MOCK = ROOT / "src" / "ai" / "mock_outputs"


def _font(size: int):
    return ImageFont.load_default(size=size)


def _card(title: str, subtitle: str, rows: list[tuple[str, str]], accent: tuple[int, int, int]) -> Image.Image:
    w, h = 1000, 630
    img = Image.new("RGB", (w, h), (246, 244, 236))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, w, 90], fill=accent)
    d.text((30, 16), title, font=_font(34), fill="white")
    d.text((30, 58), subtitle, font=_font(18), fill=(230, 230, 230))
    d.rectangle([30, 120, 210, 330], outline=(120, 120, 120), width=2)
    d.text((62, 215), "NO PHOTO", font=_font(20), fill=(140, 140, 140))
    y = 120
    for label, value in rows:
        d.text((240, y), label.upper(), font=_font(15), fill=(100, 100, 100))
        d.text((240, y + 18), value, font=_font(24), fill=(20, 20, 20))
        y += 52
    d.text((30, h - 40), "Synthetic demo document generated for a proof of concept. Not valid for any purpose.",
           font=_font(16), fill=(120, 0, 0))
    # Diagonal SPECIMEN watermark.
    mark = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    md = ImageDraw.Draw(mark)
    md.text((w // 2, h // 2), "SPECIMEN", font=_font(170), fill=(200, 0, 0, 90), anchor="mm")
    mark = mark.rotate(20, resample=Image.BICUBIC)
    img.paste(mark, (0, 0), mark)
    return img


def _dl_no(vehicle_no: str) -> str:
    """The licence number the mock AI reads for this example's DL (Rohan's is the shared default)."""
    key = "".join(ch for ch in vehicle_no.upper() if ch.isalnum())
    canned = MOCK / "examples" / key / "check_document-dl.json"
    if canned.exists():
        fields = json.loads(canned.read_text(encoding="utf-8"))["extracted_fields"]
        return next(f["value"] for f in fields if f["name"] == "dl_no")
    return "MH02 20190045217"


def draw(policy: dict, vehicle: dict, out: Path, today: date) -> None:
    reg_date = today + timedelta(days=vehicle["registration_offset_days"])
    default = _dl_no(vehicle["reg_no"]) == "MH02 20190045217"      # Rohan: matches the shared canned DL
    out.mkdir(parents=True, exist_ok=True)
    rc = _card("CERTIFICATE OF REGISTRATION", "Fictional transport authority - demo specimen", [
        ("Registration no", vehicle["reg_no"]),
        ("Owner", policy["holder_name"].upper()),
        ("Make / model", f"{vehicle['make']} {vehicle['model']} {vehicle['variant']}"),
        ("Fuel / cc / colour", f"{vehicle['fuel'].title()} / {vehicle['engine_cc']} cc / {vehicle['colour']}"),
        ("Chassis no", vehicle["chassis_no"]),
        ("Engine no", vehicle["engine_no"]),
        ("Date of registration", reg_date.isoformat()),
        ("Hypothecated to", vehicle.get("financier") or "-"),
    ], (15, 42, 74))
    rc.save(out / "rc_specimen.png")
    dl = _card("DRIVING LICENCE", "Fictional licensing authority - demo specimen", [
        ("Name", policy["holder_name"].upper()),
        ("Licence no", _dl_no(vehicle["reg_no"])),
        ("Valid from (non-transport)", (today - timedelta(days=2500)).isoformat()),
        ("Valid to (non-transport)", (today + timedelta(days=4800 if default else 4000)).isoformat()),
        ("Vehicle classes", "LMV, MCWG" if default else "LMV"),
        ("City", policy["city"]),
    ], (29, 90, 60))
    dl.save(out / "dl_specimen.png")
    print(f"Wrote {out / 'rc_specimen.png'} and {out / 'dl_specimen.png'}")


def main() -> int:
    """One RC and DL per practice claim (data/samples/examples.yaml): case01/ for Rohan Mehta, <example id>/
    for the others."""
    policies = {p["vehicle_no"]: p for p in json.loads((SEED / "policies.json").read_text(encoding="utf-8"))}
    vehicles = {v["reg_no"]: v for v in json.loads((SEED / "vehicles.json").read_text(encoding="utf-8"))}
    examples = yaml.safe_load((SAMPLES / "examples.yaml").read_text(encoding="utf-8"))["examples"]
    today = date.today()
    for ex in examples:
        folder = "case01" if ex["user_id"] == "U-CUST" else ex["id"]
        draw(policies[ex["vehicle_no"]], vehicles[ex["vehicle_no"]], SAMPLES / folder, today)
    return 0


if __name__ == "__main__":
    sys.exit(main())
