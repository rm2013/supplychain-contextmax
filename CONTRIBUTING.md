# Contributing

Thanks for helping improve the SubQ Savant Operations Co-Pilot. This document
covers local setup, the checks we expect before a pull request, and a few
conventions that keep the demo reproducible.

## Prerequisites

- Python 3.12 or newer (CI covers 3.12 and 3.13)
- Git
- Optional: Docker, for the container build
- Optional: a `SUBQ_API_KEY` for live model calls. Everything also runs
  deterministically with `SUBQ_OFFLINE=1`.

## Local setup

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
make install-dev                  # runtime + dev tooling
cp .env.example .env              # then fill in values, or set SUBQ_OFFLINE=1
pre-commit install                # optional but recommended
```

There is no build step for the frontend: the console is plain HTML, CSS, and
JavaScript served directly by FastAPI, with Bootstrap vendored under
`static/vendor/`.

## Running

```bash
make run          # live mode (needs SUBQ_API_KEY)
make offline      # deterministic demo, no API key
make docker       # container build + run
```

The console is served at <http://127.0.0.1:8000>.

## Checks before opening a pull request

```bash
make test         # pytest
make lint         # ruff check + ruff format --check
make typecheck    # mypy src scripts
make coverage     # pytest with the coverage gate
```

`pre-commit run --all-files` runs the same lint/format/type hooks.

If your change touches the evaluation harness, also run:

```bash
make eval         # fixture/mock mode (harness smoke test only)
make eval-live    # live agent mode (needs SUBQ_API_KEY, or SUBQ_OFFLINE=1)
make benchmark    # dataset generation + packet assembly timing
```

See `docs/evaluation.md` for what these modes do and do not measure.

## Repository layout

| Path | Contents |
| --- | --- |
| `src/` | FastAPI app, routes, storage, packet builder, model runners, tools, guards, HITL gate |
| `scripts/` | Synthetic dataset generator and evaluation harness |
| `tests/` | Pytest unit and endpoint tests |
| `templates/`, `static/` | Console UI |
| `docs/` | Architecture, operations, evaluation, and schema mapping |
| `data/` | Runtime JSON state and generated fixtures (gitignored, regenerable) |

`docs/architecture.md` describes the components and data flow in more detail.

## Coding conventions

- Format and lint with ruff (line length 100, target Python 3.12).
- Add type hints to new functions; keep mypy clean for `src/` and `scripts/`.
- Use Pydantic models in `src/schemas.py` for data that crosses a boundary.
- Keep model output and tool output untrusted: validate, ground IDs against the
  dataset, and never let a model decide a real-world write.
- New write-shaped behavior must stay behind the human approval gate.
- Keep the offline backend in sync with any new tool or agent behavior so the
  demo and tests still run without an API key.

## Tests

- Put tests under `tests/` and use `tmp_path`/`monkeypatch` for files and
  environment variables instead of touching the real `data/` stores.
- Prefer deterministic fixtures over live model calls. If a test needs a model
  response, stub the runner (see `tests/test_agent_runner.py`).
- Cover both the happy path and the failure path (missing data, malformed model
  output, tool errors, HITL required).

## Data, secrets, and generated files

- Never commit `.env`, API keys, or operator data. `.env` is gitignored and
  excluded from the Docker build.
- Runtime stores under `data/` are gitignored and regenerable; don't commit
  them. See `docs/operations.md` for retention and backup notes.
- Synthetic fixtures must stay deterministic for a given seed.

## Pull requests

1. Keep the change focused; describe the behavior change and any trade-offs.
2. Add or update tests and docs (`docs/`, and `CHANGELOG.md` under `Unreleased`).
3. Make sure CI (lint, mypy, tests with coverage, offline evals, Docker build)
   passes.
4. Call out anything you could not validate locally.

For security issues, do not open a public issue; see `SECURITY.md`.

## License

By contributing, you agree that your contributions are licensed under the MIT
License in `LICENSE`.
