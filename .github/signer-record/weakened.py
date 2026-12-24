"""Weaken one line of the record rules at a time. The proof must stop compiling each time.
Usage: weakened.py PACKAGE_DIR"""
import re, shutil, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
PKG = Path(sys.argv[1]).resolve()
FILE = "FastPayV3/SignerRecord.lean"
EDITS = [
    ("unedited", None, None),
    ("sign an input that has a tombstone", "!r.tombstones.contains i &&", "true &&"),
    ("sign an input recorded for another lock", "r.entries.all fun e => e.input != i || e.lock == c.lock", "r.entries.all fun e => e.input != i || true"),
    ("prune without leaving the input reference", """tombstones := (r.entries.filter fun e =>
      !decide (P < e.lock.recovery.recoveryClosesAtHeight)).map (·.input) ++ r.tombstones""", "tombstones := r.tombstones"),
    ("drop retired inputs without counting them", "retired := gone ++ r.retired", "retired := r.retired"),
    ("keep every entry but never refuse a closed order", "{ r with prunedThrough := max r.prunedThrough P }",
     "{ r with prunedThrough := min r.prunedThrough P }"),
]
def run(job):
    n, (name, old, new) = job
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "p"
        shutil.copytree(PKG, copy)
        text = (copy / FILE).read_text()
        if old:
            assert text.count(old) == 1, name
            (copy / FILE).write_text(text.replace(old, new))
        r = subprocess.run(["lake", "build", "--wfail", "FastPayV3.SignerRecord"], cwd=copy, capture_output=True, text=True)
        lines = (copy / FILE).read_text().splitlines()
        hits = {int(x) for x in re.findall(r"error: \S*SignerRecord\.lean:(\d+):", r.stdout + r.stderr)}
        where = sorted({next(re.match(r"theorem (\S+)", l).group(1) for l in reversed(lines[:h]) if l.startswith("theorem ")) for h in hits})
        ok = r.returncode == 0 if old is None else r.returncode != 0 and ("tombstones_sign_as_kept_entries" if n == 5 else "SignerRecord.Sound.act") in where
        return ok, f"{'PASS' if ok else 'FAIL'}  copy {n}: {name}: " + ("all proofs pass" if r.returncode == 0 else "proof fails at " + ", ".join(where))
with ThreadPoolExecutor(3) as pool:
    results = list(pool.map(run, enumerate(EDITS)))
print("\n".join(line for _, line in results))
sys.exit(not all(ok for ok, _ in results))
