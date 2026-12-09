# adlc (this repository)

- **Language:** Python 3.11+
- **Install:** `pip install -r validators/requirements.txt`
- **Tests:** from `validators/`: `python -m pytest -q`
- **Coverage:** `pytest --cov=adlc --cov-report=xml` (cobertura `coverage.xml`; `adlc diff-coverage --include '*validators/adlc/*.py'`)
- **Lint:** none required beyond the validators; do not invent a style guide
- **Default approved paths (framework work):** `validators/adlc/**`, `validators/tests/**`, `core/**`, `agents/**`, `adapters/**`, `skills/**`, `evals/**`, `README.md`
- **Pack:** `python -m adlc pack` (default mosip). This repo is the core + packs, not a MOSIP service.
- **No TestRig / JaCoCo** here. System tests of ADLC Framework are `python -m adlc evals --pack frozen --run` and `cold-start`.
