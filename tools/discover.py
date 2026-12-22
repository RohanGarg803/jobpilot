"""Find which candidate companies have a live Greenhouse/Lever/Ashby board with jobs in India.

  python tools/discover.py name1 name2 ...     (or no args: uses tools/candidates.txt)
Prints a YAML snippet you can paste into companies.yaml.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from jobpilot import sources  # noqa: E402
from jobpilot.filters import INDIA, is_intern  # noqa: E402

names = sys.argv[1:] or [l.strip() for l in (Path(__file__).parent / "candidates.txt").read_text().split()
                         if l.strip() and not l.startswith("#")]
found = {"greenhouse": [], "lever": [], "ashby": []}
for name in dict.fromkeys(names):
    for src, fn in sources.FETCHERS.items():
        jobs = fn(name)
        if not jobs:
            continue
        india = [j for j in jobs if INDIA.search(j.location) or j.country.upper() in ("IN", "IND")]
        interns = [j for j in india if is_intern(j)]
        print(f"HIT {src:<10} {name:<28} total={len(jobs):<4} india={len(india):<4} india_interns={len(interns)}")
        if india:
            found[src].append(name)
print("\n# ---- paste into companies.yaml ----")
for src, ns in found.items():
    print(f"{src}:")
    for n in ns:
        print(f"  - {n}")
