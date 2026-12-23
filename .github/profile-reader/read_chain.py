"""Read a real validator profile chain with the Python tools of one checkout.
Usage: read_chain.py LABEL NODE_BINARY DATA_DIR CHECKOUT"""
import datetime as dt, importlib.util, inspect, json, shutil, socket, subprocess, sys, tempfile, time
from pathlib import Path
label, binary, data, checkout = sys.argv[1:5]
sys.path[:0] = [f"{checkout}/python", f"{checkout}/scripts"]
from postfiat_rpc import pq_wallet
from postfiat_rpc.client import PostFiatRpcClient
from postfiat_rpc.compact_votes import accepting_voters
spec = importlib.util.spec_from_file_location("observer", f"{checkout}/scripts/validator-uptime-observer.py")
observer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(observer)
tmp = Path(tempfile.mkdtemp())
shutil.copytree(data, tmp / "node")
with socket.socket() as probe:
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
server = subprocess.Popen([binary, "rpc-serve", "--unsafe-devnet-json-storage", "--data-dir", tmp / "node", "--bind-host", "127.0.0.1",
                           "--port", str(port), "--ready-file", tmp / "ready", "--max-requests", "400"], stdout=subprocess.DEVNULL)

def attempt(name, f):
    try:
        print(f"{label} {name}: {f()}", flush=True)
    except ValueError as e:
        print(f"{label} {name}: REFUSED, {e}", flush=True)

def read(height):
    [block] = client.blocks(from_height=height, limit=1)
    header, scheme = block["header"], client.validators(height)["vote_scheme"]
    extra = [header] if "header" in inspect.signature(accepting_voters).parameters else []
    def f():
        voters = accepting_voters(client, height, header["certificate"], *extra)
        assert {int(v.rsplit("-", 1)[1]) for v in voters} == set(header["certificate"]["precommit"]["signer_positions"])
        return f"{len(voters)} of {len(header['certificate']['validators'])} validators voted, quorum {header['certificate']['quorum']}"
    attempt(f"block {height} {scheme}", f)

def observe():
    source, now, first = observer.Source(f"tcp://127.0.0.1:{port}"), dt.datetime(2026, 12, 21, 12, tzinfo=dt.timezone.utc), 3
    real = source.call
    early = client.blocks(from_height=first, limit=1)[0]["header"]["block_hash"]
    # The first poll sees the chain at height 3, the second sees all of it.
    source.call = lambda m, p=None: {**real(m, p), "block_height": first, "block_tip_hash": early} if m == "status" else real(m, p)
    state = observer.poll(None, [source], "local", now)
    source.call = real
    blocks = observer.poll(state, [source], "local", now + dt.timedelta(minutes=5))["days"]["2026-12-21"]["blocks"]
    return "votes credited " + ", ".join(f"block {h}: {len(b['credited'])}" for h, b in blocks.items())

try:
    until = time.monotonic() + 60
    while not (tmp / "ready").exists():
        assert server.poll() is None and time.monotonic() < until, "node did not start"
        time.sleep(0.05)
    client = PostFiatRpcClient(f"127.0.0.1:{port}")
    for height in range(1, client.status()["block_height"] + 1):
        read(height)
    attempt("PQ wallet checkpoint", lambda: f"accepted at height {pq_wallet.snapshot(client)[1]['height']}")
    attempt("uptime observer", observe)
finally:
    server.terminate()
    server.wait(20)
