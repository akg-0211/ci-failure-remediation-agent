# CI Failure Remediation Agent

An AI agent that reads the logs of a failed CI/CD build, finds the root cause, and suggests the fix, the way an on-call engineer would triage a red pipeline.

> **Status: in active development.** The CI pipeline, local CI script, LLM diagnosis agent, 11-case labeled dataset, and evaluation script are working; the remaining pieces are listed in the [Roadmap](#roadmap).

## Why

When a build fails, someone has to scroll through hundreds of log lines, find the real error, and work out the fix. Most failures fall into a small number of patterns (missing dependency, typo, broken Dockerfile, bad config), so a lot of this triage can be automated.

## How it works

```mermaid
flowchart LR
    A[Push / PR] --> B[GitHub Actions CI<br/>build, run, smoke test]
    B -- fails --> C[Failed run log]
    C --> D[Extract error section]
    D --> E[Redact secrets]
    E --> F[Local LLM<br/>Qwen3 via Ollama]
    F --> G["JSON diagnosis<br/>evidence, category, root_cause,<br/>file, change, confidence"]
    G --> H[Compare with labeled<br/>expected answer]
```

1. **CI pipeline** (`.github/workflows/ci.yml`): runs pytest, builds the Dockerized FastAPI app, starts the container, runs a `curl` smoke test, and dumps the container logs if anything fails.
2. **Error extraction** (`agent/diagnose.py`): strips timestamps, drops the repeated `env:` / `shell:` lines GitHub prints for every step, keeps the lines around errors and tracebacks, and always keeps everything after the last `##[error]` (the container logs, where the real cause is usually printed).
3. **Secret redaction**: GitHub tokens, API keys, and passwords are masked before the log is sent to any model.
4. **Diagnosis**: a local Qwen3 model (Ollama, temperature 0, JSON mode) must return the log line that shows the cause (`evidence`), a `category`, the `root_cause`, the `file` to edit and the exact `change`. The output is schema-checked, and the model is re-asked if the JSON is invalid or the server errors or times out.
5. **Evaluation** (`agent/eval.py`): every failure case is run several times; the agent's category is checked against the labeled `expected.json`, and the suggested fix is checked for the expected file and token.

## Repository layout

```
agent/diagnose.py        Log extraction, redaction, and LLM diagnosis
agent/eval.py            Runs failure cases N times and reports accuracy
sample_app/              FastAPI app + Dockerfile that the pipeline builds
sample_app/test_main.py  pytest tests for the sample app
.github/workflows/       GitHub Actions CI pipeline
scripts/local_ci.sh      Runs the same pipeline locally in one command
failures/<case>/         Labeled failure case: log.txt, expected.json, files/ (repo snapshot at failure time)
```

Each failure case also lives on its own branch (for example `failure/01-missing-dependency`), so the failing build can be reproduced at any time.

## Quick start

Requirements: Docker, Git Bash or any Linux shell, Python 3.11, and [Ollama](https://ollama.com) with `qwen3` pulled.

**Run the CI pipeline locally**

```bash
bash scripts/local_ci.sh          # build, run, smoke test; exit 0 = pass, 1 = fail
bash scripts/local_ci.sh 9000     # same, on a different host port
```

The script retries the smoke test while the app starts, stops early if the container crashes, prints the container logs on failure, and always cleans up the container.

**Diagnose a failed build**

```bash
pip install -r requirements.txt
python agent/diagnose.py failures/01_missing_dependency
```

Example output (real run on case 01; wording varies between runs):

```json
{
  "evidence": "ModuleNotFoundError: No module named 'requests'",
  "category": "missing_dependency",
  "root_cause": "The 'requests' Python package is missing, which is required by the application.",
  "file": "requirements.txt",
  "change": "Add 'requests' to the requirements.txt file.",
  "confidence": 1,
  "fix": "In requirements.txt: Add 'requests' to the requirements.txt file."
}
```

## Failure cases

Fourteen reproducible failures, each injected into the sample app on its own branch (`failure/NN-...`). Results are from 3 runs per case. Cases 12-14 are held-out: they were written after all tuning, and each label was committed before the agent was ever run on that case.

| # | Case | Expected category | Category | Fix check |
|---|------|-------------------|----------|-----------|
| 01 | `requests` missing from requirements | missing_dependency | 3/3 | 3/3 |
| 02 | `FastAPi` import typo | import_typo | 3/3 | 3/3 |
| 03 | Missing `:` in `def home()` | syntax_error | 3/3 | 3/3 |
| 04 | Dockerfile `--port 8080`, CI uses 8000 | port_mismatch | 3/3 | 3/3 |
| 05 | `COPY requirement.txt` typo | dockerfile_error | 3/3 | 3/3 |
| 06 | Base image `python:3.11-slimm` | dockerfile_error | 3/3 | 3/3 |
| 07 | `fastapi==99.0.0` does not exist | dependency_version_error | 3/3 | 3/3 |
| 08 | `APP_ENV` env var not set | config_error | 3/3 | 0/3 (see below) |
| 09 | `CMD main:ap` instead of `main:app` | dockerfile_error | 0/3 | 0/3 |
| 10 | `/add` returns `a - b`, pytest fails | test_failure | 3/3 | 3/3 |
| 11 | uvicorn bound to `127.0.0.1` in the container | dockerfile_error | 0/3 | 0/3 |
| 12 | `-p 8001:8000` in `ci.yml` (held-out) | port_mismatch | 3/3 | 0/3 |
| 13 | `return` not indented under `def add` (held-out) | syntax_error | 3/3 | 3/3 |
| 14 | `httpx` removed from the pytest install step (held-out) | missing_dependency | 0/3 | 0/3 |

Case 08 has more than one valid fix. The agent suggests a default value in `main.py`; the label expects `-e APP_ENV=test` in `ci.yml`. The keyword check marks the valid alternative as wrong.

In cases 12 and 14 the bug is in `ci.yml`, but the agent blames the Dockerfile every time.

## Evaluation

```bash
python agent/eval.py 3                 # run every case 3 times
python agent/eval.py 3 06 07 08        # run only some cases
```
**Baseline (no file context, log only):**

The script reports the dev set (cases 01-11) and the held-out set (12-14) separately. Case 11 counts as dev because it was inspected during experiments. The table below is the log-only baseline; the file context experiment further down changes the picture.

| Set | Cases | Category accuracy | Full accuracy (category and fix) | Cases right in all 3 runs |
|-----|-------|-------------------|----------------------------------|---------------------------|
| Dev (01-11) | 11 | 27/33 = 82% | 24/33 = 73% | 8/11 |
| Held-out (12-14) | 3 | 6/9 = 67% | 3/9 = 33% | 1/3 |
| All | 14 | 33/42 = 79% | 27/42 = 64% | 9/14 |

Full accuracy means the category is right and the suggested fix names the right file and token. The fix check is a keyword filter: each `expected.json` lists tokens (for example `ci.yml`, `APP_ENV`) that the suggested fix must mention. A token written as a list means any one of them is enough (case 14). The check catches vague or wrong-target fixes, but it cannot tell whether a fix points in the right direction, and it is unfair when several fixes are valid.

History:
- With a 5-line context window around each error, cases 01-10 scored 24/30 (80%). In case 04 the line that names the cause (`Uvicorn running on http://0.0.0.0:8080`) sat 8 lines after the error and was cut off. Widening the window to 10 lines gave 30/30 category on those cases, but only 15/30 full accuracy once the fix check was added.
- Case 11 was added later. The old pipeline scored 0/3 on it.
- Stripping the `env:` noise and keeping everything after the last `##[error]` put the right line in front of the model for case 11, but the model still gave the wrong category. On its own this change did not help.
- Asking the model for `evidence`, `file` and `change` raised full accuracy on the dev set from 15/33 to 24/33. Part of that gain comes from the format: naming a file makes the keyword check easier to pass. Category accuracy dropped because case 09 went from 3/3 to 0/3.
- The three held-out cases were then run once, after all changes. A full re-run of the dev set gave exactly the same counts as the first run (27/33 and 24/33).

### File context experiment

**Problem:** a CI log often does not show the buggy file (e.g. the wrong `-p 8001:8000` lives in `ci.yml`, not in the log). I added snapshots of the 4 repo files (`Dockerfile`, `ci.yml`, `main.py`, `requirements.txt`) per case under `failures/<case>/files/` and pass them to the model next to the log.

I compared three variants, each run 3 times per case on the same 14 cases:

| Variant | Dev category | Dev full | Held-out category | Held-out full | All category | All full |
|---|---|---|---|---|---|---|
| No files (baseline) | 27/33 (82%) | 24/33 (73%) | 6/9 (67%) | 3/9 (33%) | 33/42 (79%) | 27/42 (64%) |
| Files + extra system-prompt line | 25/33 (76%) | 22/33 (67%) | 6/9 (67%) | 6/9 (67%) | 31/42 (74%) | 28/42 (67%) |
| **Files, no extra line (default)** | **33/33 (100%)** | **27/33 (82%)** | 6/9 (67%) | 3/9 (33%) | **39/42 (93%)** | **30/42 (71%)** |

*Dev = cases 01-11, held-out = 12-14. "Full" = category correct AND the fix mentions the expected tokens.*

**What I learned**
- File context helps where the bug is visible only in a file: cases 09 (`main:ap` in the Dockerfile) and 11 (`127.0.0.1`) went from failing to 3/3.
- One added sentence in the system prompt ("compare the log with the files") flipped cases 04 and 12 to `dockerfile_error`(when the line was unconditional), even with no files attached. I found this with an ablation (files off, line on; then both off). That line is now behind `FILES_NOTE=1` and off by default.
- The small CPU model is brittle: one sentence can change answers, so every change must be tested alone.
- Held-out category accuracy did not improve (67% before and after). Case 14 is still 0/3: the model follows the log's `httpx2` hint instead of the missing install.

Without file context, the held-out set shows: the dev numbers overstate real accuracy. When the bug is in `main.py` (case 13) the agent works. When it is in `ci.yml` (cases 12, 14) the agent blames the Dockerfile in all 6 runs. In case 14 the log itself says `pip install httpx2`, and the agent followed that hint and picked the wrong category.

Known limitations:
- The held-out set is only 3 cases, so its percentages are rough. The extractor window and prompt were tuned while looking at cases 01-10, and case 11 was inspected during experiments.
- Case 14 still fails with file context (0/3). The log's `httpx2` hint pulls the model toward `dockerfile_error`, and the files do not change that.
- The local model is small and runs on CPU (about 3-4 tokens/s): tiny prompt changes can flip answers, a full 14-case x 3-run eval takes about 35 minutes, and the model needs a long timeout (300 s).
- Self-reported confidence is not calibrated: wrong answers often come with 0.8-0.95.
- 14 cases on one small app is a small, self-made dataset, not a benchmark.
- Dev 100% is tuned: I changed the prompt/extractor while looking at these cases. It is not a real accuracy figure.
- Cases 12-14 were used to evaluate file context, so they are no longer clean held-out data. New held-out cases (15+) are needed.
- The keyword check is both too strict (08, 10, 12: valid fixes fail) and too lenient (04: "change EXPOSE 8000 to 8080" is the wrong direction but passes). "Full" accuracy is only an estimate.
- Each variant was run once (3 runs per case), so run-to-run variance is not measured.
- Numbers come from a CPU-only laptop; results on other hardware may differ.

## Roadmap

- [x] Dockerized FastAPI sample app
- [x] GitHub Actions pipeline with smoke test and log capture on failure
- [x] Local CI script (`scripts/local_ci.sh`)
- [x] Error extraction, secret redaction, structured JSON diagnosis with a local LLM
- [x] 14 labeled failure cases and an evaluation script that reports accuracy
- [x] JSON schema validation with retry on invalid output
- [x] Check the quality of the suggested fix in the eval (keyword check)
- [x] Ask the model for evidence, file and change
- [x] Add clean held-out cases (12-14) and report dev vs held-out accuracy separately
- [x] Give the agent file context (Dockerfile, ci.yml) when the log alone is not enough
- [ ] New clean held-out cases (15+), labels committed before the agent is run on them
- [ ] Fetch failed-run logs automatically via the GitHub REST API
- [ ] Escalate low-confidence diagnoses to a cloud LLM (Anthropic/OpenAI API)
- [ ] RAG over past failures to ground suggested fixes
- [ ] Open fix pull requests automatically (PyGithub)
- [ ] MCP server exposing the agent as tools
- [ ] Trivy container-image scan in CI
- [ ] Kubernetes deployment manifests
- [ ] pytest suite (CI step and 2 API tests exist; suite not yet expanded)