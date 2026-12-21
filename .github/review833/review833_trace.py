"""Review helper for postfiatorg/postfiatl1v2 PR #833 (not part of the PR). Runs the PR's test_sol_testnet_relay tests one
at a time under sys.settrace and reports, for every `raise` statement in ops/sol-live/sol_testnet_relay.py (found with
ast), which tests executed that line. A raise line counts as covered only if a test executed it.
Run from ops/sol-live: python3 -B review833_trace.py"""
import ast, collections, hashlib, os, sys, threading, unittest
from pathlib import Path

SRC = Path(os.path.realpath("sol_testnet_relay.py"))
raw = SRC.read_bytes()
tree = ast.parse(raw)
raises = sorted({n.lineno for n in ast.walk(tree) if isinstance(n, ast.Raise)})
print(f"REVIEW833 trace file sol_testnet_relay.py sha256 {hashlib.sha256(raw).hexdigest()} raise_statements {len(raises)}")

hits = collections.defaultdict(set)
current = [None]


def local(frame, event, arg):
    if event == "line" and frame.f_lineno in raise_set:
        hits[frame.f_lineno].add(current[0])
    return local


_real = {}


def glob(frame, event, arg):
    f = frame.f_code.co_filename
    if f not in _real:
        _real[f] = os.path.realpath(f) == str(SRC)
    return local if _real[f] else None


raise_set = set(raises)
suite = unittest.defaultTestLoader.loadTestsFromName("test_sol_testnet_relay")


def flatten(s):
    for t in s:
        if isinstance(t, unittest.TestSuite):
            yield from flatten(t)
        else:
            yield t


ok = True
for test in flatten(suite):
    current[0] = test.id().split(".")[-1]
    result = unittest.TestResult()
    sys.settrace(glob); threading.settrace(glob)
    try:
        test.run(result)
    finally:
        sys.settrace(None); threading.settrace(None)
    status = "ok" if result.wasSuccessful() else "FAIL"
    ok &= result.wasSuccessful()
    print(f"REVIEW833 traced {current[0]} {status}")

lines = raw.decode("utf-8").split("\n")
covered = 0
for n in raises:
    by = sorted(hits.get(n, ()))
    covered += bool(by)
    print(f"REVIEW833 raise L{n} {'covered' if by else 'UNTESTED'} {','.join(by) or '-'} | {lines[n - 1].strip()[:90]}")
print(f"REVIEW833 raise_totals statements {len(raises)} covered {covered} untested {len(raises) - covered}")
if not covered:
    print("REVIEW833 trace saw no raise line: the tracer did not attach to the relay file")
    ok = False
sys.exit(0 if ok else 1)
