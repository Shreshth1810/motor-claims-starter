Sample photos and documents for demos and the Gemini AI test (synthetic only, no real customer data).

## Practice claims (Case 1)

`examples.yaml` lists five practice claims: own damage up to Rs 50,000, low risk, digital review, repaired cashless
at Speedline Motors. Each is a different customer, car and accident, so the depreciation, deductible and shares
come out differently. The landing page lists them with a "Report as ..." button; the report page shows what to
type, and the garage's estimate screen has a "Fill in the practice estimate" button.

| Example | Customer | Car | Shows | Insurer pays | Customer pays |
|---|---|---|---|---|---|
| ex1-swift-divider | Rohan Mehta | Swift, MH 02 DN 4521 | plastic and paint at 50%, Rs 1,000 deductible | 19,945.00 | 10,263.00 |
| ex2-i10-pillar | Imran Qureshi | Grand i10 Nios, MH 43 BK 7723 | a metal part on an older car | 30,004.50 | 14,245.50 |
| ex3-scorpio-scrape | Zoya Siddiqui | Scorpio-N, MH 02 FX 3310 | zero-dep cover, Rs 2,000 deductible | 34,627.20 | 2,000.00 |
| ex4-thar-barricade | Meera Joshi | Thar, MH 02 LM 4410 | SUV prices, metal at 25% | 21,269.60 | 14,272.00 |
| ex5-innova-windshield | Farhan Shaikh | Innova Crysta, MH 01 EF 9001 | glass at 0%, voluntary deductible | 16,834.40 | 5,302.40 |

The test `tests/cases/test_case_01_examples.py` checks these figures, so the table stays true.

## Documents

- `case01/` (Rohan Mehta) and one folder per other example (`ex2-i10-pillar/`, ...): `rc_specimen.png` and
  `dl_specimen.png`, fictional RC and driving licence drawn by `python scripts/make_samples.py` from the seed data
  and marked SPECIMEN. Run the script again before a demo: the dates come from today's date.
- To add yourself: two or three photos of each damaged car and a short walkaround video (up to 100 MB; under
  about 15 MB keeps the AI call quicker). Use photos you have the right to use, with no number plates or people
  that can be recognised.

With `LLM_PROVIDER=mock` in `.env.local` (tests always use mock) the AI answers are canned per car and any image
works. With Gemini switched on, the damage analysis really looks at the photos and the video.
Do not send these files to Gemini until KPMG confirms that sample images may be sent.
