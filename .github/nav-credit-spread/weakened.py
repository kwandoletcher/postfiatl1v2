"""Break the tool in one way at a time. The tests must fail on every copy, and pass on the copy with no change."""
import concurrent.futures
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TOOL = Path(sys.argv[1]).resolve()
BREAKS = [
    ("control (no change)", "", ""),
    ("ignore the discount factor", 'price / (strike * math.exp(-rate * years))', 'price / strike'),
    ("count rises as risk", "if move is not None and move < 0 else 0.0", "if move is not None else 0.0"),
    ("use the hour that is still open", "end, total = (t - self.start) // HOUR, 0.0", "end, total = (t - self.start) // HOUR + 1, 0.0"),
    ("forecast from missing hours", "if seen < self.fill * hours:", "if seen < 1:"),
    ("accept any open interest", 'p["open_interest_usd"] >= gates["min_open_interest_usd"]', "True"),
    ("accept any width", 'p["ask"] <= gates["max_ask_over_bid"] * p["bid"]', "True"),
    ("use strikes over half the price", 'if p["strike"] <= self.barrier * p["forward"]]', "]"),
    ("accept an old volatility index", "> 2 * HOUR:", "> 9999 * HOUR:"),
    ("give an unknown venue the best figure", "return max(seen)", "return min(seen)"),
    ("show not covered as zero", 'line.update(method="not covered", basis=venue["why"])', 'line.update(method="none", low=0.0, high=0.0, basis=venue["why"])'),
    ("accept negative holdings", 'or any(h["value"] < 0 for h in coin["holdings"])', ""),
    ("hide the crash share", 'if found["market"] is not None:', "if False:"),
    ("compare the model with the bid", '< p["ask"]]', '< p["bid"]]'),
    ("skip the netting in the replay", "max(0.0, gross - crash)", "gross"),
    ("let the replay read the current hour's index", "index[c][t - HOUR] / base[c]", "index[c].get(t, index[c][t - HOUR]) / base[c]"),
    ("drop the premium", "for c in coins)) * premium", "for c in coins))"),
]


def attempt(item):
    name, old, new = item
    with tempfile.TemporaryDirectory() as folder:
        copy = Path(folder) / "tool"
        shutil.copytree(TOOL, copy, ignore=shutil.ignore_patterns("__pycache__"))
        path = copy / "nav_credit_spread.py"
        text = path.read_text(encoding="utf-8")
        if old:
            if text.count(old) != 1:
                return name, False, f"the text to break is there {text.count(old)} times"
            path.write_text(text.replace(old, new), encoding="utf-8")
        compile(path.read_text(encoding="utf-8"), str(path), "exec")
        run = subprocess.run([sys.executable, "-m", "unittest", "test_nav_credit_spread"], cwd=copy, capture_output=True, text=True)
        failed = sorted(set(re.findall(r"^(?:FAIL|ERROR): (\w+)", run.stderr, re.M)))
        return name, (run.returncode == 0) == (not old), f"exit {run.returncode}, failing: {', '.join(failed) or 'none'}"


with concurrent.futures.ThreadPoolExecutor(4) as pool:
    results = list(pool.map(attempt, BREAKS))
for name, good, detail in results:
    print("OK " if good else "BAD", f"{name}: {detail}")
bad = sum(not good for _, good, _ in results)
print(f"unexpected results: {bad}")
sys.exit(bool(bad))
