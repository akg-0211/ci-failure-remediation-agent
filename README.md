# CI Failure Remediation Agent
 
An AI agent that reads the logs of a failed CI/CD build, finds the root cause, and suggests the fix, the way an on-call engineer would triage a red pipeline.
 
> **Status: in active development.** The CI pipeline, local CI script, LLM diagnosis agent, 10-case labeled dataset, and evaluation script are working; the remaining pieces are listed in the [Roadmap](#roadmap).
 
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
    F --> G["JSON diagnosis<br/>category, root_cause, fix, confidence"]
    G --> H[Compare with labeled<br/>expected answer]
```
 
1. **CI pipeline** (`.github/workflows/ci.yml`): runs pytest, builds the Dockerized FastAPI app, starts the container, runs a `curl` smoke test, and dumps the container logs if anything fails.
2. **Error extraction** (`agent/diagnose.py`): strips timestamps and keeps only the lines around errors and tracebacks, so the model reads signal instead of noise.
3. **Secret redaction**: GitHub tokens, API keys, and passwords are masked before the log is sent to any model.
4. **Diagnosis**: a local Qwen3 model (Ollama, temperature 0, JSON mode) returns a structured diagnosis. The output is schema-checked, and the model is re-asked if the JSON is invalid or the server errors.
5. **Evaluation** (`agent/eval.py`): every failure case is run several times and the agent's category is checked against the labeled `expected.json`.
## Repository layout
 
```
agent/eval.py          Runs every failure case N times and reports accuracy
sample_app/test_main.py  pytest tests for the sample app
sample_app/            FastAPI app + Dockerfile that the pipeline builds
.github/workflows/     GitHub Actions CI pipeline
scripts/local_ci.sh    Runs the same pipeline locally in one command
agent/diagnose.py      Log extraction, redaction, and LLM diagnosis
failures/<case>/       Labeled failure cases: log.txt + expected.json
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
 
Example output:
 
```json
{
  "category": "missing_dependency",
  "root_cause": "main.py imports 'requests' but it is not in requirements.txt, so it is not installed in the image.",
  "fix": "Add 'requests' to sample_app/requirements.txt",
  "confidence": 0.95
}
```
 
## Failure cases

Ten reproducible failures, each injected into the sample app on its own branch (`failure/NN-...`):

| # | Case | Expected category | Agent (3 runs) |
|---|------|-------------------|----------------|
| 01 | `requests` missing from requirements | missing_dependency | 3/3 |
| 02 | `FastAPi` import typo | import_typo | 3/3 |
| 03 | Missing `:` in `def home()` | syntax_error | 3/3 |
| 04 | Dockerfile `--port 8080`, CI uses 8000 | port_mismatch | 0/3 |
| 05 | `COPY requirement.txt` typo | dockerfile_error | 3/3 |
| 06 | Base image `python:3.11-slimm` | dockerfile_error | 3/3 |
| 07 | `fastapi==99.0.0` does not exist | dependency_version_error | 3/3 |
| 08 | `APP_ENV` env var not set | config_error | 3/3 |
| 09 | `CMD main:ap` instead of `main:app` | dockerfile_error | 0/3 |
| 10 | `/add` returns `a - b`, pytest fails | test_failure | 3/3 |

## Evaluation

```bash
python agent/eval.py 3     # run every case 3 times
```

Result on 10 cases x 3 runs:

- Category accuracy: **30/30 (100%)**
- Full accuracy (category is right and the suggested fix names the right file and token): **15/30 (50%)**, 5/10 cases fully right in all 3 runs

The fix check is a keyword filter: each `expected.json` lists tokens (for example `ci.yml`, `APP_ENV`) that the suggested fix must mention. It catches vague or wrong-target fixes, but it cannot tell whether a fix points in the right direction.

History: with a 5-line context window around each error, the result was 24/30 (80%). In case 04 the line that names the cause (`Uvicorn running on http://0.0.0.0:8080`) sat 8 lines after the error line and was cut off. Widening the window to 10 lines fixed cases 04 and 09.

Known limitations:
- The window was tuned on the same 10 cases it is evaluated on, so 100% overstates real accuracy. Unseen cases are needed to measure generalisation.
- The agent finds the category reliably but often gives vague or wrong fixes (cases 04, 05, 08, 09, 10), even though its prompt asks for the exact change and the file name.
- A wider window adds noise and can hit the 6000-character cap on longer logs.
- Self-reported confidence is not calibrated: wrong answers often come with 0.8-0.9.
- Answers are not fully deterministic even at temperature 0, which is why each case is run 3 times.
- 10 cases on one small app is a small, self-made dataset, not a benchmark.

## Roadmap

- [x] Dockerized FastAPI sample app
- [x] GitHub Actions pipeline with smoke test and log capture on failure
- [x] Local CI script (`scripts/local_ci.sh`)
- [x] Error extraction, secret redaction, structured JSON diagnosis with a local LLM
- [x] 10 labeled failure cases and an evaluation script that reports accuracy
- [x] JSON schema validation with retry on invalid output
- [ ] Fetch failed-run logs automatically via the GitHub REST API
- [ ] Escalate low-confidence diagnoses to a cloud LLM (Anthropic/OpenAI API)
- [ ] RAG over past failures to ground suggested fixes
- [ ] Open fix pull requests automatically (PyGithub)
- [ ] MCP server exposing the agent as tools
- [ ] Trivy container-image scan in CI
- [ ] Kubernetes deployment manifests
- [x] Check the quality of the suggested fix in the eval (keyword check)
- [ ] Add unseen test cases for a fair accuracy number, and improve fix quality (prompt, file context)
- [ ] pytest suite (CI step and 2 API tests exist; suite not yet expanded)