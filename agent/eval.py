import json
import sys
import time
from pathlib import Path

from diagnose import diagnose, load_files

FAILURES = Path(__file__).resolve().parent.parent / "failures"
DEFAULT_RUNS = 3


def fix_ok(result: dict, must_mention: list) -> bool:
    """Every required token must appear in the suggested fix (case-insensitive).
    A token written as a list means 'any one of these is enough'."""
    fix = str(result.get("fix", "")).lower()
    for token in must_mention:
        options = token if isinstance(token, list) else [token]
        if not any(o.lower() in fix for o in options):
            return False
    return True


def main():
    # usage: python agent/eval.py [runs] [case numbers...]
    #   python agent/eval.py 3          all cases, 3 runs each
    #   python agent/eval.py 1 04 11    only cases 04 and 11, 1 run each
    args = sys.argv[1:]
    runs = int(args[0]) if args else DEFAULT_RUNS
    wanted = args[1:]
    cases = sorted(p for p in FAILURES.iterdir()
                   if p.is_dir() and (not wanted or p.name[:2] in wanted))
    if not cases:
        print(f"No case matches {wanted}")
        return

    HELD_OUT_FROM = 12   # cases 12 and up were written after tuning and never used to tune anything
    started = time.time()
    stats = {g: {"runs": 0, "cat": 0, "full": 0, "full_cases": 0, "cases": 0}
             for g in ("dev", "held-out")}

    print(f"{'case':<28}{'category':<10}{'full (cat+fix)'}")
    for case in cases:
        log = (case / "log.txt").read_text(encoding="utf-8", errors="replace")
        expected = json.loads((case / "expected.json").read_text(encoding="utf-8"))
        must = expected.get("fix_must_mention", [])

        files = load_files(case)
        results = [diagnose(log, files) for _ in range(runs)]
        cat = [r["category"] == expected["category"] for r in results]
        full = [c and fix_ok(r, must) for c, r in zip(cat, results)]

        group = "held-out" if int(case.name[:2]) >= HELD_OUT_FROM else "dev"
        s = stats[group]
        s["runs"] += runs
        s["cat"] += sum(cat)
        s["full"] += sum(full)
        s["full_cases"] += all(full)
        s["cases"] += 1
        print(f"{case.name:<28}{sum(cat)}/{runs:<8}{sum(full)}/{runs}")

        # show one example where the category was right but the fix lacked a required token
        bad = [r["fix"] for r, c, f in zip(results, cat, full) if c and not f]
        if bad:
            print(f"    fix missing {must}: {str(bad[0])[:110]!r}")

    print()
    for group, s in stats.items():
        if s["cases"] == 0:
            continue
        print(f"[{group}]  {s['cases']} cases x {runs} runs")
        print(f"  Category accuracy        : {s['cat']}/{s['runs']} = {100 * s['cat'] / s['runs']:.0f}%")
        print(f"  Full accuracy (cat + fix): {s['full']}/{s['runs']} = {100 * s['full'] / s['runs']:.0f}%")
        print(f"  Cases fully right in all {runs} runs: {s['full_cases']}/{s['cases']}")
    print(f"Time: {(time.time() - started) / 60:.1f} min")


if __name__ == "__main__":
    main()