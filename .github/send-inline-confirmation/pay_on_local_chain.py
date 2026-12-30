"""Pay on a throwaway local chain with the old and the fixed Python client, and record every call.

    pay_on_local_chain.py NODE_BINARY OLD_REPO FIXED_REPO NEW_FOLDER

Four generated validators on this machine, loopback only, no real keys. Six payments, one per block, each sent
with the repository's own `scripts/pftl-transfer.py send --poll-finality` through the block's proposer:
plain, with a memo, and with the node's RPC process paused (SIGSTOP) right after its first reply.
Writes `result.json` in NEW_FOLDER, and the node's whole first reply to the first payment as `first_reply.json`.
Exits 1 if any payment differs from what `CASES` says.
"""
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

node, old, fixed, run = (Path(a).resolve() for a in sys.argv[1:5])
run.mkdir(parents=True, exist_ok=False)
CHAIN, V = "postfiat-local", 4
BASE = int(os.environ.get("BASE_PORT", "26100"))
PAUSED_POLL = os.environ.get("PAUSED_POLL_TIMEOUT", "120")
os.environ["POSTFIAT_PREWARM_SHIELDED_VERIFIER"] = "1"
dirs = [run / f"validator-{i}" for i in range(V)]
wallet, topology = run / "wallet", run / "topology.json"
logs = run / "logs"
logs.mkdir()
children = []


def cmd(name, *args, check=True):
    p = subprocess.run([node, *map(str, args)], capture_output=True, text=True, timeout=100, cwd=run)
    if check and p.returncode:
        raise SystemExit(f"{name} exit {p.returncode}: {p.stderr[-1500:]}")
    return p.stdout


def serve(name, *args):
    child = subprocess.Popen([node, *map(str, args)], stdout=open(logs / f"{name}.out", "w"), stderr=open(logs / f"{name}.err", "w"))
    children.append(child)
    return child


def wait(check, seconds, what):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return
        time.sleep(0.2)
    raise SystemExit(f"timed out waiting for {what}")


def listening(port):
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        return True
    except OSError:
        return False


def height(i):
    try:
        return json.loads(cmd("status", "status", "--data-dir", dirs[i], check=False))["block_height"]
    except (ValueError, KeyError):
        return -1


def pay(label, repo, block, memo=False, pause=False):
    """One payment through the proposer of `block`, with a pass-through that records each call."""
    data, port = dirs[block % V], BASE + 200 + block
    ready = run / f"rpc-{block}.ready.json"
    key = data / "validator_keys.json"
    rpc = serve(f"rpc-{block}", "rpc-serve", "--unsafe-devnet-json-storage", "--unsafe-devnet-file-signer", "--data-dir", data,
                "--port", port, "--bind-host", "127.0.0.1", "--max-requests", "500", "--ready-file", ready,
                "--allow-mempool-submit-finality", "--finality-topology", topology, "--finality-key-file", key,
                "--finality-proposal-key-file", key, "--finality-artifact-root", run / f"finality-{block}")
    wait(ready.exists, 60, f"the RPC of block {block}")
    calls, tap = [], socket.socket()
    tap.bind(("127.0.0.1", 0))
    tap.listen(64)

    def relay(conn):
        try:
            with conn, socket.create_connection(("127.0.0.1", port), timeout=60) as up:
                source, answers = conn.makefile("rb"), up.makefile("rb")
                for line in source:
                    call = {"method": json.loads(line)["method"], "at": time.time(), "answered": None, "reply": None}
                    calls.append(call)
                    up.sendall(line)
                    raw = answers.readline()
                    call["answered"], call["reply"] = time.time(), json.loads(raw)
                    if pause and call["method"].endswith("_finality"):
                        os.kill(rpc.pid, signal.SIGSTOP)
                    conn.sendall(raw)
        except (OSError, ValueError):
            pass

    def accept():
        while True:
            try:
                conn, _ = tap.accept()
            except OSError:
                return
            threading.Thread(target=relay, args=(conn,), daemon=True).start()

    threading.Thread(target=accept, daemon=True).start()
    argv = [sys.executable, str(repo / "scripts/pftl-transfer.py"), "send", "--to", "pf" + "f" * 40, "--amount", "1",
            "--endpoint", f"127.0.0.1:{tap.getsockname()[1]}", "--wallet-dir", str(wallet), "--chain-id", CHAIN,
            "--poll-finality", "--poll-timeout-seconds", PAUSED_POLL if pause else "120",
            "--timeout-seconds", "40" if pause else "60"]
    if memo:
        argv += ["--memo-data", b"invoice-7".hex()]
    start = time.time()
    p = subprocess.run(argv, capture_output=True, text=True, timeout=300, env=dict(os.environ, PYTHONPATH=str(repo / "python")))
    end = time.time()
    answered = sum(1 for c in calls if c["method"] == "tx" and c["reply"] and c["reply"].get("ok"))
    if pause:
        os.kill(rpc.pid, signal.SIGCONT)
    submit = next((c for c in calls if c["method"].endswith("_finality")), None)
    if submit is None or not submit["reply"] or not submit["reply"].get("ok"):
        raise SystemExit(f"{label}: no confirmed first reply\n{p.stdout[-1500:]}\n{json.dumps(submit)[:1500]}")
    reply, report = submit["reply"]["result"], json.loads(p.stdout)
    if not (run / "first_reply.json").exists():
        (run / "first_reply.json").write_text(json.dumps(submit["reply"], indent=1) + "\n")
    f = reply["finality"]
    qc = f["block"]["header"].get("consensus_v2_commit", {}).get("precommit_qc", {})
    wait(lambda: all(height(i) >= block for i in range(V)), 90, f"block {block} on every validator")
    tap.close()
    rpc.terminate()
    rpc.wait(timeout=15)
    got = report.get("result") or {}
    return {
        "payment": label, "block": block, "submit": submit["method"], "tx_id": reply["tx_id"],
        "first_reply": {
            "finality is": "a list" if isinstance(f, list) else "one report", "has local_hot_finality": "local_hot_finality" in f,
            "names this payment": f["tx_id"] == reply["tx_id"] == f["receipt"]["tx_id"], "confirmed": f["confirmed"],
            "receipt accepted": f["receipt"]["accepted"], "receipt code": f["receipt"]["code"], "height": f["block"]["header"]["height"],
            "precommit votes": len(qc.get("votes", [])), "votes needed": qc.get("quorum"),
            "round_ok": reply["round_ok"], "certified_sends_deferred": reply["certified_sends_deferred"]},
        "calls_after_first_reply": [c["method"] for c in calls if c["at"] > submit["answered"]],
        "answered_after_first_reply": answered,
        "seconds_from_first_reply_to_exit": round(end - submit["answered"], 2),
        "exit": p.returncode, "ok": report.get("ok"),
        "result": {k: got.get(k) for k in ("finalized", "pending", "finality_timeout", "confirmation")},
        "stderr": p.stderr.strip().replace(str(reply["tx_id"]), "TX_ID"),
    }


FINAL = {"finalized": True, "pending": False, "finality_timeout": False, "confirmation": "rpc_confirmed"}
UNSURE = {"finalized": False, "pending": True, "finality_timeout": True, "confirmation": "pending"}
CASES = [
    ("old client, plain", old, {}, FINAL, True), ("fixed client, plain", fixed, {}, FINAL, False),
    ("old client, memo", old, {"memo": True}, FINAL, True), ("fixed client, memo", fixed, {"memo": True}, FINAL, False),
    ("old client, node paused after its first reply", old, {"pause": True}, UNSURE, True),
    ("fixed client, node paused after its first reply", fixed, {"pause": True}, FINAL, False),
]
rows, wrong = [], []
try:
    faucet = run / "faucet.json"
    heights = ["--activation-height", "2"]
    cmd("init", "init-consensus-v2", "--data-dir", dirs[0], "--chain-id", CHAIN, "--node-id", "validator-0", "--validators", V,
        *heights, "--faucet-key-output", faucet)
    wallet.mkdir()
    cmd("keygen", "wallet-keygen", "--chain-id", CHAIN, "--account-index", "0", "--master-seed-hex", "11" * 32,
        "--key-file", wallet / "transparent-0.key.json", "--backup-file", wallet / "transparent-0.backup.json")
    sender = json.loads((wallet / "transparent-0.key.json").read_text())["address"]
    cmd("fund", "batch-transfer", "--data-dir", dirs[0], "--key-file", faucet, "--to", sender, "--amount", "20000000",
        "--batch-file", run / "fund.json")
    cmd("apply", "apply-batch", "--data-dir", dirs[0], "--batch-file", run / "fund.json")
    cmd("export", "snapshot-export", "--data-dir", dirs[0], "--snapshot-dir", run / "snapshot")
    for i in range(1, V):
        cmd("import", "snapshot-import", "--data-dir", dirs[i], "--snapshot-dir", run / "snapshot", "--node-id", f"validator-{i}")
        shutil.copy2(dirs[0] / "validator_keys.json", dirs[i] / "validator_keys.json")
    cmd("topology", "topology-consensus-v2", "--chain-id", CHAIN, "--validators", V, *heights, "--base-port", BASE,
        "--rpc-base-port", BASE + 100, "--hosts", ",".join(["127.0.0.1"] * V), "--output", topology)
    for i, d in enumerate(dirs):
        serve(f"validator-{i}", "transport-validator-serve", "--unsafe-devnet-file-signer", "--unsafe-devnet-json-storage", "--data-dir", d,
              "--topology", topology, "--key-file", d / "validator_keys.json", "--vote-dir", d / "transport_votes",
              "--bind-host", "127.0.0.1", "--max-connections", "5000", "--timeout-ms", "60000")
    wait(lambda: all(listening(BASE + 2 * i) for i in range(V)), 900, "four validators")
    for n, (label, repo, how, want, polls) in enumerate(CASES):
        row = pay(label, repo, n + 2, **how)
        rows.append(row)
        ok = row["result"] == want and bool(row["calls_after_first_reply"]) == polls and row["first_reply"]["confirmed"] is True \
            and row["exit"] == 0 and bool(row["stderr"]) == (want is UNSURE)
        if not ok:
            wrong.append(label)
        print(("ok   " if ok else "WRONG"), label, "|", row["seconds_from_first_reply_to_exit"], "s |", len(row["calls_after_first_reply"]),
              "more calls |", row["result"], "|", row["stderr"][:120], flush=True)
finally:
    for child in children:
        if child.poll() is None:
            child.send_signal(signal.SIGCONT)
            child.terminate()
    for child in children:
        try:
            child.wait(timeout=15)
        except subprocess.TimeoutExpired:
            child.kill()
(run / "result.json").write_text(json.dumps(rows, indent=1) + "\n")
raise SystemExit(1 if wrong or len(rows) != len(CASES) else 0)
