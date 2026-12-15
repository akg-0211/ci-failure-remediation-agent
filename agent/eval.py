import json
import sys
from pathlib import Path

from diagnose import diagnose

FAILURES = Path(__file__).resolve().parent.parent / "failures"
DEFAULT_RUNS = 3


def fix_ok(result: dict, must_mention: list) -> bool:
    """The suggested fix must contain every required token (case-insensitive)."""
    fix = str(result.get("fix", "")).lower()
    return all(token.lower() in fix for token in must_mention)


def main():
    runs = int(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_RUNS
    total_runs = cat_hits = full_hits = full_cases = 0
    cases = sorted(p for p in FAILURES.iterdir() if p.is_dir())

    print(f"{'case':<28}{'category':<10}{'full (cat+fix)'}")
    for case in cases:
        log = (case / "log.txt").read_text(encoding="utf-8", errors="replace")
        expected = json.loads((case / "expected.json").read_text(encoding="utf-8"))
        must = expected.get("fix_must_mention", [])

        results = [diagnose(log) for _ in range(runs)]
        cat = [r["category"] == expected["category"] for r in results]
        full = [c and fix_ok(r, must) for c, r in zip(cat, results)]

        total_runs += runs
        cat_hits += sum(cat)
        full_hits += sum(full)
        full_cases += all(full)
        print(f"{case.name:<28}{sum(cat)}/{runs:<8}{sum(full)}/{runs}")

        # show one example where the category was right but the fix lacked a required token
        bad = [r["fix"] for r, c, f in zip(results, cat, full) if c and not f]
        if bad:
            print(f"    fix missing {must}: {str(bad[0])[:110]!r}")

    print()
    print(f"Category accuracy        : {cat_hits}/{total_runs} = {100 * cat_hits / total_runs:.0f}%")
    print(f"Full accuracy (cat + fix): {full_hits}/{total_runs} = {100 * full_hits / total_runs:.0f}%")
    print(f"Cases fully right in all {runs} runs: {full_cases}/{len(cases)}")


if __name__ == "__main__":
    main()