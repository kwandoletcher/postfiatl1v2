"""Ask both nodes to pack the same two moves, from copies of the same chain data.

usage: compare.py FIXTURES NODE_MAIN NODE_PR CHECK_INPUT LOG
Prints a log and writes the one-line results to $GITHUB_OUTPUT for the step names.
"""
import copy, json, os, shutil, subprocess, sys

fixtures, main, pr, check, log = sys.argv[1:]
exports = json.load(open(f"{fixtures}/exports.json"))
base, moves = exports["base_route_config"], exports["exports"]
work = os.path.abspath("work")
os.makedirs(work, exist_ok=True)
out = open(log, "w")
outputs = open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a")


def say(text):
    print(text, flush=True)
    out.write(text + "\n")


def result(name, text):
    outputs.write(f"{name}={text}\n")


def node(binary, *arguments, chain=f"{fixtures}/chain"):
    """Run one node command on a fresh copy of the chain data."""
    shutil.rmtree(f"{work}/chain", ignore_errors=True)
    shutil.copytree(chain, f"{work}/chain")
    done = subprocess.run([binary, *arguments, "--data-dir", f"{work}/chain"], capture_output=True, text=True)
    error = next((line for line in done.stderr.splitlines() if line.startswith("error")), "")
    return done.returncode, error, done.stdout


def checked(*files):
    lines = subprocess.run([check, *files], capture_output=True, text=True, check=True).stdout.splitlines()
    for line in lines:
        say(f"  {line}")
    return [line.split(": ", 1)[1] for line in lines]


say("== The chain, verified block by block by main's node")
code, error, text = node(main, "verify-blocks")
report = json.loads(text)
assert code == 0 and report["verified"]
say(f"{report['block_count']} blocks, verified {report['verified']}")
result("blocks", report["block_count"])
code, error, text = node(main, "navcoin-bridge-routes")
route = json.loads(text)["routes"][0]
ledger = json.JSONDecoder().raw_decode(open(f"{fixtures}/chain/ledger.json").read())[0]
price = next(a["nav_per_unit"] for a in ledger["nav_assets"] if a["asset_id"] == route["native_nav_asset_id"])
say(f"Price now: {price / 1e6:.2f}, reading {route['latest_finalized_nav_epoch']}")

for number, move in enumerate(moves, 1):
    names = ["--packet-hash", move["packet_hash"], "--prior-checkpoint", move["prior_checkpoint_v1"]]
    names_v2 = ["--packet-hash", move["packet_hash"], "--prior-checkpoint", move["prior_checkpoint_v2"], "--base-route-config", base]
    v1, v2 = "pftl-uniswap-receipt-witness", "pftl-uniswap-export-proof-input"
    say(f"\n== Move {number}: {move['amount_atoms']:,} units to {move['ethereum_recipient']}")
    say(f"$ postfiat-node {v1} {' '.join(names)}")
    code, error, _ = node(main, v1, *names)
    say(f"main: exit {code}, {error}")
    assert code == 1
    result(f"main{number}", error.split(" failed: ")[1].split(";")[0])
    files = []
    for label, command in (("v1", [v1, *names]), ("v2", [v2, *names_v2])):
        code, error, text = node(pr, *command)
        say(f"PR {label}: exit {code}, {len(text):,} bytes {error}")
        assert code == 0
        files.append(f"{work}/move{number}-{label}.json")
        open(files[-1], "w").write(text)
    packed = json.loads(text)["witness"]
    assert packed["mint_packet"]["mint_amount_atoms"] == move["amount_atoms"]
    assert packed["mint_packet"]["ethereum_recipient"] == move["ethereum_recipient"]
    reading = packed["mint_packet"]["pricing_nav_epoch"]
    assert reading < route["latest_finalized_nav_epoch"]
    say(f"packed: block {packed['block']['header']['height']}, price reading {reading}")
    between = [step["block"]["header"] for step in packed["finality_ancestry"]]
    changes = [header["height"] for header in between if header["batch_kind"] == "governance"]
    if changes:
        say(f"the v2 record crosses the validator key change in block {changes[0]}")
    verdicts = checked(*files)
    assert verdicts == ["accepted, 1120 public bytes", "accepted, 1312 public bytes"], verdicts
    result(f"pr{number}", f"{move['amount_atoms']:,} units, block {packed['block']['header']['height']}, V1 and V2 checks accept")

result("price", f"reading {reading} when both left, reading {route['latest_finalized_nav_epoch']} now")
say("\n== Altered copies of move 2's V2 record")
good = json.load(open(f"{work}/move2-v2.json"))
other = json.load(open(f"{work}/move1-v2.json"))
edits = {
    "route": lambda r: r["witness"]["route_state_after"].update(paused=True),
    "receipt": lambda r: r["witness"]["receipt"].update(amount_atoms=9_000_000),
    "amount": lambda r: r["witness"]["mint_packet"].update(mint_amount_atoms=9_000_000),
    "recipient": lambda r: r["witness"]["mint_packet"].update(ethereum_recipient=moves[0]["ethereum_recipient"]),
    "block-text": lambda r: r.update(target_payload_json=other["target_payload_json"]),
}
files = []
for name, edit in edits.items():
    record = copy.deepcopy(good)
    edit(record)
    files.append(f"{work}/altered-{name}.json")
    json.dump(record, open(files[-1], "w"))
refused = [verdict for verdict in checked(*files) if verdict.startswith("refused")]
result("altered", f"{len(refused)} of {len(edits)} refused")

say("\n== Requests the PR's command turns down")
v2, move = "pftl-uniswap-export-proof-input", moves[0]
prior = ["--prior-checkpoint", move["prior_checkpoint_v2"]]
cases = {
    "wrong base digest": ["--packet-hash", move["packet_hash"], "--base-route-config", "5b" * 48],
    "unknown move": ["--packet-hash", "c3" * 48, "--base-route-config", base],
    "both kinds at once": ["--packet-hash", move["packet_hash"], "--target-block", moves[1]["prior_checkpoint_v2"]],
}
turned_down = 0
for name, arguments in cases.items():
    code, error, _ = node(pr, v2, *prior, *arguments)
    say(f"{name}: exit {code}, {error}")
    turned_down += code == 1
result("bad", f"{turned_down} of {len(cases)} turned down")
