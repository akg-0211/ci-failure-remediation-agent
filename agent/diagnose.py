import json
import os
import re
import sys
from pathlib import Path

import requests

OLLAMA_URL = "http://localhost:11434/api/chat"
MODEL = "qwen3"
TIMEOUT = 300         # seconds to wait for the model on one call (CPU is slow)
NUM_CTX = int(os.environ.get("NUM_CTX", "8192"))   # context window; log + repo files + answer must fit
HEAD_CHARS = 250      # from a very long line, keep this many characters from the start...
TAIL_CHARS = 250      # ...and this many from the end
MAX_RETRIES = 2       # how many times to re-ask the model if its answer has the wrong shape
FILE_NAMES = ("Dockerfile", "ci.yml", "main.py", "requirements.txt")
REQUIRED_KEYS = {"evidence", "category", "root_cause", "file", "change", "confidence"}
TEXT_KEYS = ("evidence", "root_cause", "file", "change")

CATEGORIES = ["missing_dependency", "import_typo", "syntax_error",
              "port_mismatch", "dockerfile_error", "dependency_version_error",
              "config_error", "test_failure", "other"]

def system_prompt(has_files: bool) -> str:
    """The instructions for the model. The note about repository files is only added when files are given."""
    files_note = (
        "You may also be given the repository files (Dockerfile, ci.yml, main.py, requirements.txt) "
        "as they were when the build failed.\n"
        "The cause can be in those files and not in the log, so compare the log with the files.\n"
    ) if (has_files and os.environ.get("FILES_NOTE", "0") == "1") else ""
    return f"""You are a CI/CD failure diagnosis assistant.
You will be given the relevant part of a failed GitHub Actions log for a Python FastAPI app built with Docker.
{files_note}Find the root cause and suggest the smallest fix.
Reply ONLY with JSON in this exact shape:
{{"evidence": "one line copied exactly from the log that shows the cause",
 "category": one of {CATEGORIES},
 "root_cause": "one or two sentences",
 "file": "the repository file that must be edited (a file name, not a log)",
 "change": "the exact change to make in that file",
 "confidence": a number between 0 and 1}}"""


def shorten(line: str) -> str:
    """Keep the start and the end of a very long line, cut the middle."""
    if len(line) <= HEAD_CHARS + TAIL_CHARS:
        return line
    return line[:HEAD_CHARS] + " ...[truncated]... " + line[-TAIL_CHARS:]


def clean_noise(lines: list) -> list:
    """Drop GitHub's env:/shell: blocks. They repeat in every step and push the real error far away."""
    out, in_env = [], False
    for l in lines:
        if l.strip() == "env:":
            in_env = True
            continue
        if in_env and re.match(r"^\s{2}\S+: ", l):
            continue
        in_env = False
        if l.startswith("shell: "):
            continue
        out.append(l)
    return out


def extract_error_section(log: str, context: int = 10, max_chars: int = 6000) -> str:
    """Keep the lines around errors, plus everything the failing step's follow-up printed."""
    lines = log.splitlines()
    # remove GitHub timestamps like 2026-11-13T22:10:01.1234567Z
    lines = [re.sub(r"^\d{4}-\d{2}-\d{2}T\S+Z\s?", "", l) for l in lines]
    lines = clean_noise([shorten(l) for l in lines])
    keywords = ("error", "exception", "traceback", "failed", "not found")
    hits = [i for i, l in enumerate(lines) if any(k in l.lower() for k in keywords)]
    if not hits:
        return "\n".join(lines[-80:])[-max_chars:]
    keep = set()
    for i in hits:
        keep.update(range(max(0, i - context), min(len(lines), i + context + 1)))
    # everything after the last ##[error] (up to "Post job cleanup") is usually the container logs,
    # which is where the real cause is printed
    errors = [i for i, l in enumerate(lines) if l.startswith("##[error]")]
    if errors:
        end = next((i for i in range(errors[-1], len(lines)) if lines[i].startswith("Post job cleanup")), len(lines))
        keep.update(range(errors[-1], end))
    section = "\n".join(lines[i] for i in sorted(keep))
    return section[-max_chars:]


def redact(text: str) -> str:
    """Hide tokens and passwords before the text goes to any model."""
    text = re.sub(r"gh[pousr]_[A-Za-z0-9]{20,}", "[REDACTED_GITHUB_TOKEN]", text)
    text = re.sub(r"(?i)(api[_-]?key|token|secret|password)\s*[=:]\s*\S+", r"\1=[REDACTED]", text)
    return text


def load_files(case_dir) -> dict:
    """Read the repository files saved for one case (failures/NN_x/files/). Missing files are skipped."""
    folder = Path(case_dir) / "files"
    files = {}
    for name in FILE_NAMES:
        path = folder / name
        if path.exists():
            files[name] = path.read_text(encoding="utf-8", errors="replace")
    return files


def format_files(files: dict) -> str:
    """Turn {name: content} into labelled text blocks for the prompt (secrets redacted)."""
    return "\n\n".join(f"--- {name} ---\n{redact(text).rstrip()}" for name, text in files.items())


def is_valid(result) -> bool:
    """All keys present, a known category, non-empty text fields, confidence between 0 and 1."""
    return (
        isinstance(result, dict)
        and REQUIRED_KEYS <= result.keys()
        and result["category"] in CATEGORIES
        and all(isinstance(result[k], str) and result[k].strip() for k in TEXT_KEYS)
        and isinstance(result["confidence"], (int, float))
        and 0 <= result["confidence"] <= 1
    )


def call_model(messages: list) -> str:
    payload = {
        "model": MODEL,
        "messages": messages,
        "stream": False,
        "think": False,
        "format": "json",
        "options": {"temperature": 0, "num_ctx": NUM_CTX},
    }
    resp = requests.post(OLLAMA_URL, json=payload, timeout=TIMEOUT)
    resp.raise_for_status()
    return resp.json()["message"]["content"]


def diagnose(log_text: str, files: dict = None) -> dict:
    section = redact(extract_error_section(log_text))
    user_text = f"Failed CI log:\n{section}"
    if files:
        user_text += f"\n\nRepository files when the build failed:\n{format_files(files)}"
    messages = [
        {"role": "system", "content": system_prompt(bool(files))},
        {"role": "user", "content": user_text},
    ]
    for attempt in range(MAX_RETRIES + 1):
        try:
            raw = call_model(messages)
        except requests.RequestException as e:
            print(f"[attempt {attempt + 1}] model server error: {e}", file=sys.stderr)
            raw = ""
        try:
            result = json.loads(raw)
        except json.JSONDecodeError:
            result = None
        if is_valid(result):
            result["fix"] = f"In {result['file']}: {result['change']}"
            return result
        print(f"[retry {attempt + 1}/{MAX_RETRIES}] invalid model output: {raw[:120]!r}", file=sys.stderr)
        messages.append({"role": "assistant", "content": raw})
        messages.append({"role": "user", "content": (
            "Your reply did not match the required JSON shape. Reply ONLY with JSON with exactly these keys: "
            f"evidence, category (one of {CATEGORIES}), root_cause, file, change, confidence (0 to 1)."
        )})
    return {"evidence": "", "category": "other", "root_cause": "model never returned valid JSON",
            "file": "", "change": "", "fix": "", "confidence": 0.0}


def main():
    case_dir = Path(sys.argv[1])
    log_text = (case_dir / "log.txt").read_text(encoding="utf-8", errors="ignore")
    result = diagnose(log_text, load_files(case_dir))
    print(json.dumps(result, indent=2))

    expected_file = case_dir / "expected.json"
    if expected_file.exists():
        expected = json.loads(expected_file.read_text(encoding="utf-8"))
        match = result.get("category") == expected["category"]
        print(f"\nExpected category: {expected['category']}  ->  {'MATCH' if match else 'MISMATCH'}")


if __name__ == "__main__":
    main()