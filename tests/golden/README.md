# Golden set for the distil prompt

Each folder in `cases/` holds a condensed session (`digest.md`), optionally the existing cards the distiller
is shown (`context.txt`), and the hand-written expectation (`expect.json`, with a `why`).

- `run_golden.py` sends every digest through `prompts/distill.md` with headless `claude -p`. It spends model
  usage (about $0.03 to $0.10 per case) and is run by hand only. Unit tests never run it.
- `golden.py` loads cases and checks replies; `tests/test_golden_cases.py` tests it without a model.
- Digests are built from the scrubbed fixtures in `tests/fixtures/transcripts/` or from scrubbed real sessions.
  A digest must end before any `/engram:note` in the session, or it leaks a drafted card into the input.

Known gap: every current case expects no card, so the set cannot yet catch a prompt that has become too
strict. The next cases to add are real sessions that deserve a card.
