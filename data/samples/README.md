Sample photos and documents for demos and the Gemini AI test (synthetic only, no real customer data).

## case01/ (the happy path: Rohan Mehta, Maruti Suzuki Swift MH 02 DN 4521)

- `rc_specimen.png`, `dl_specimen.png`: fictional RC and driving licence, drawn by `python scripts/make_samples.py`
  from the seed data and marked SPECIMEN. Run the script again before a demo: the dates come from today's date.
- To add yourself: two or three photos of a hatchback with a broken front bumper and grille and a dented bonnet,
  and a short walkaround video (up to 100 MB; under about 15 MB keeps the AI call quicker). Use photos you have the right to use, with no number plates
  or people that can be recognised.

With `LLM_PROVIDER=mock` in `.env.local` (tests always use mock) the AI answers are canned and any image works.
With Gemini switched on, the damage analysis really looks at these photos and the video.
Do not send these files to Gemini until KPMG confirms that sample images may be sent.
