import json
import sys
from pathlib import Path

from diagnose import diagnose

FAILURES = Path(__file__).resolve().parent.parent / "failures"
DEFAULT_RUNS = 3


def main():
    runs = int(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_RUNS
    total_hits = 0
    total_runs = 0
    all_correct_cases = 0
    cases = sorted(p for p in FAILURES.iterdir() if p.is_dir())

    print(f"{'case':<28}{'expected':<26}{'hits':<8}answers")
    for case in cases:
        log = (case / "log.txt").read_text(encoding="utf-8", errors="replace")
        expected = json.loads((case / "expected.json").read_text(encoding="utf-8"))["category"]
        answers = [diagnose(log)["category"] for _ in range(runs)]
        hits = sum(a == expected for a in answers)
        total_hits += hits
        total_runs += runs
        all_correct_cases += hits == runs
        print(f"{case.name:<28}{expected:<26}{hits}/{runs:<6}{answers}")

    print()
    print(f"Per-run accuracy : {total_hits}/{total_runs} = {100 * total_hits / total_runs:.0f}%")
    print(f"Always correct   : {all_correct_cases}/{len(cases)} cases (all {runs} runs right)")


if __name__ == "__main__":
    main()