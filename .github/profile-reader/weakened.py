"""Run the new tests on copies of the tools with one rule removed. Every copy must fail; the unedited copy must pass.
Usage: weakened.py CHECKOUT"""
import re, shutil, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
root = Path(sys.argv[1]).resolve()
READER, OBSERVER = "python/postfiat_rpc/compact_votes.py", "scripts/validator-uptime-observer.py"
COPIES = [
    ("unedited", None, None, None),
    ("certificate id not compared", READER, '"certificate_id": qc["certificate_id"], ', '"certificate_id": certificate["precommit"]["certificate_id"], '),
    ("signer positions not compared", READER, "[names.index(v) for v in voters]}", 'certificate["precommit"]["signer_positions"]}'),
    ("registry root not compared", READER, 'or certificate["registry_root"] != registry["registry_root"]\n', "\n"),
    ("header's certificate id not compared", READER, ' or header["certificate_id"] != qc["certificate_id"]', ""),
    ("header's block hash not compared", READER, ' or qc["block"]["block_id"] != header["block_hash"]', ""),
    ("committee not compared", READER, 'or certificate["validators"] != names or', "or"),
    ("quorum not compared", READER, ' or certificate["quorum"] != qc["quorum"]', ""),
    ("prepare accepted as precommit", READER, 'or qc["phase"] != "precommit" or', "or"),
    ("round height not compared", READER, ' or qc["round"]["height"] != height', ""),
    ("block height not compared", READER, ' or qc["block"]["height"] != height', ""),
    ("second vote set accepted", READER, 'if "votes" in certificate or "vote_set" in certificate:', "if False:"),
    ("missing commit not refused", READER, "if not header.get(\"consensus_v2_commit\"):\n        raise", "if False:\n        raise"),
    ("missing precommit in the commit not refused", READER, "if not qc:\n        raise", "if False:\n        raise"),
    ("vote scheme not compared with the registry", READER, "if any(tag != vote_tag for _, tag, _ in votes):", "if False:"),
    ("key size not checked", READER, ' or len(r["public_key_hex"]) != 2 * key_bytes', ""),
    ("key scheme not checked", READER, 'r["algorithm_id"] != scheme or ', ""),
    ("reference accepted before activation", READER, 'if "vote_set" in certificate or "precommit" in certificate:', 'if "vote_set" in certificate:'),
    ("wallet does not pass the header", "python/postfiat_rpc/pq_wallet.py", "cert, header)", "cert)"),
    ("browser wallet does not pass the header", "python/postfiat_rpc/pq_browser.py", "cert, b)", "cert)"),
    ("observer reads the reference as votes", OBSERVER, "block_voters(header, registry,", "compact_voters(cert, 1, registry,"),
    ("observer accepts a reference without a registry", OBSERVER, ' or "precommit" in cert:', ":"),
]
def trial(case):
    name, file, old, new = case
    with tempfile.TemporaryDirectory() as tmp:
        for part in ("python/postfiat_rpc", "scripts"):
            shutil.copytree(root / part, Path(tmp) / part, ignore=shutil.ignore_patterns("__pycache__"))
        (Path(tmp) / "python/tests").mkdir()
        for test in ("test_profile_block_votes.py", "test_compact_votes.py"):
            shutil.copy(root / "python/tests" / test, Path(tmp) / "python/tests")
        if file:
            text = (Path(tmp) / file).read_text()
            assert text.count(old) == 1, (name, text.count(old))
            (Path(tmp) / file).write_text(text.replace(old, new))
        run = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "python/tests"], cwd=tmp,
                             env={"PYTHONPATH": "python", "PATH": "/usr/bin:/bin"}, capture_output=True, text=True)
        return name, run.returncode, re.findall(r"^FAILED \S+::(\S+(?:\[[^\]]*\])?)", run.stdout, re.M), run.stdout.strip().splitlines()[-1]
bad = 0
with ThreadPoolExecutor(6) as pool:
    for name, code, failed, last in pool.map(trial, COPIES):
        ok = code == (0 if name == "unedited" else 1) and (name == "unedited" or failed)
        bad += not ok
        print(f"{'ok ' if ok else 'BAD'} {name}: {last}" + (f" | {failed[0]}" if failed else ""))
print(f"{len(COPIES) - 1} weakened copies, {bad} surprises")
sys.exit(bad > 0)
