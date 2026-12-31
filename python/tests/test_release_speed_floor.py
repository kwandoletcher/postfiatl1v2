"""scripts/release-speed-floor: rule R4 of docs/specs/payment-latency-v1.md."""

from __future__ import annotations

import contextlib
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/release-speed-floor"
RULES = json.loads((ROOT / "scripts/release-speed-floor.json").read_text(encoding="utf-8"))
SPEC = (ROOT / "docs/specs/payment-latency-v1.md").read_text(encoding="utf-8")

SHARE = "POSTFIAT_VALIDATOR_TX_SHARE"
ACCEPT = "POSTFIAT_VALIDATOR_TX_SHARE_ACCEPT"
HELLO = "POSTFIAT_VALIDATOR_SESSION_HELLO"
RELAY = "POSTFIAT_VALIDATOR_ATTENDANCE_RELAY"
REFRESH = "PROPOSER_REFRESH_ENABLED"
CERTIFY = "FASTPAY_CERTIFY_ENABLED"
ON, OFF = {"state": "on"}, {"state": "off"}
HEALTHY = {SHARE: ON, ACCEPT: ON, HELLO: ON, RELAY: ON, "--poll-ms": {"state": "on", "number": 250}}
PROXY = {REFRESH: ON, CERTIFY: ON}
FIRST = datetime(2026, 12, 31, 12, tzinfo=timezone.utc)
LAYOUT = {"layout": "test-six", "client_position": "beside-the-proxy"}


def load():
    loader = importlib.machinery.SourceFileLoader("release_speed_floor", str(SCRIPT))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("release_speed_floor", loader))
    with mock.patch.object(sys, "dont_write_bytecode", True):
        loader.exec_module(module)
    return module


def stamp(offset_s: float) -> str:
    return (FIRST + timedelta(seconds=offset_s)).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def reading(name: str, settings: dict | None = None, start: float = -600, read: float = 600, **extra) -> dict:
    process = "proxy" if name == "proxy" else "validator"
    return {"schema": "release-speed-reading-v1", "process": process, "name": name, "started_at": stamp(start),
            "read_at": stamp(read), "program_sha256": "ab" * 32,
            "settings": settings or (PROXY if process == "proxy" else HEALTHY), **extra}


def payment(number: int, wait_ms: float | None = 1000.0, step: str = "normal-payment", **extra) -> dict:
    row = {"step": step, "setup": False, "id": hashlib.sha3_384(f"{step}{number}".encode()).hexdigest(),
           "amount_atoms": 2000, "fee_atoms": 40, "measured_at": stamp(number * 3), "wait_ms": wait_ms,
           "accepted": True, "balance_visible_ms": 1500.0}
    return {**row, **extra}


def summary(rows: list[dict], **extra) -> dict:
    """One line of measurements.jsonl, with the runner's own arithmetic."""
    times = sorted(r["wait_ms"] for r in rows if r["accepted"] and r["wait_ms"] is not None)
    good = sum(r["accepted"] for r in rows)
    return {"schema": "feature-measurement-v1", "step": rows[0]["step"], "source": "simulated", "release": "test",
            "commit": "1234567", "machines": "one machine", **LAYOUT, "network": "speed-test", "validators": 6,
            "measured_at": rows[0]["measured_at"], "tries": len(rows), "confirmed": good, "refused": len(rows) - good,
            "wait_ms": {"p50": times[-(-len(times) // 2) - 1] if times else None}, **extra}


def floor(median_ms: float = 1000.0, **extra) -> dict:
    return {**LAYOUT, "validators": 6, "payment": "normal-payment", "median_ms": median_ms, "payments": 50,
            "provisional": False, "source": "test", **extra}


class JudgeCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.readings = [reading(f"validator-{i}") for i in range(6)] + [reading("proxy")]
        self.rows = [payment(i) for i in range(50)]
        self.meta: dict = {}
        self.pending = None
        self.floors = [floor()]
        self.fastpay_on = False
        self.names = [f"validator-{i}" for i in range(6)]
        self.payments = True

    def write(self, name: str, *rows) -> Path:
        path = self.root / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        return path

    def judge(self) -> tuple[int, str]:
        self.write("run/state.json", {"next": len(self.rows), "pending": self.pending})
        self.write("run/samples.jsonl", *self.rows)
        kinds = dict.fromkeys(row["step"] for row in self.rows)
        self.write("run/measurements.jsonl",
                   *[summary([r for r in self.rows if r["step"] == kind], **self.meta) for kind in kinds])
        rules = {**RULES, "floors": self.floors, "fastpay": {**RULES["fastpay"], "on": self.fastpay_on}}
        command = [sys.executable, str(SCRIPT), "--rules", str(self.write("rules.json", rules)), "judge",
                   "--topology", str(self.write("topology.json", {
                       "chain_id": "speed-test", "peers": [{"node_id": name} for name in self.names]}))]
        if self.payments:
            command += ["--payments", str(self.root / "run")]
        # One file per machine, as an operator has them.
        command += [str(self.write(f"{i}.reading", row)) for i, row in enumerate(self.readings)]
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        self.assertEqual(result.stderr, "")
        return result.returncode, result.stdout

    def expect(self, code: int, *lines: str, absent: tuple[str, ...] = ()) -> str:
        got, output = self.judge()
        for line in lines:
            self.assertIn(line, output)
        for line in absent:
            self.assertNotIn(line, output)
        self.assertEqual(got, code, output)
        self.assertEqual("release check: complete" in output, code == 0, output)
        return output


class ReleaseSpeedFloor(JudgeCase):
    def test_release_speed_floor(self):
        """A healthy release today: two parts pass and FastPay keeps it from being complete."""
        self.rows = [payment(i, 1000.0 + i) for i in range(50)]
        self.expect(3, "settings: pass. 6 settings are on in 6 validators and 1 proxy\n",
                    "normal payments: pass. 50 payments, 50 different IDs, 0 failed, 0 without a time, "
                    "median 1.024 s, 102.4% of the floor 1.000 s\n",
                    f"FastPay payments: not measured. FastPay is switched off until v2. proxy: {CERTIFY} is on, read but not judged\n",
                    "release check: not complete\n",
                    f"read validator-5: started {stamp(-600)}, read {stamp(600)}, program {'ab' * 32}, {SHARE} on",
                    f"--poll-ms 250\nread proxy: ", f"{REFRESH} on, {CERTIFY} on\n",
                    absent=("floor to add",))

    def test_complete_needs_all_three_parts(self):
        self.fastpay_on = True
        self.rows += [payment(60 + i, 300.0, "fast-payment") for i in range(50)]
        self.floors += [floor(290.0, payment="fast-payment")]
        self.expect(0, "FastPay payments: pass. 1 setting is on in 1 proxy. ", "median 0.300 s, 103.4% of the floor",
                    "release check: complete\n")
        self.floors[1]["median_ms"] = 249.9
        self.expect(1, "FastPay payments: fail.", "more than 120%", "release check: failed\n")
        self.rows = self.rows[:50]
        self.expect(3, "FastPay payments: not measured.", "the run has no FastPay payments")

    def test_fastpay_setting_is_only_reported_while_fastpay_is_off(self):
        self.readings[-1] = reading("proxy", {REFRESH: ON, CERTIFY: OFF})
        self.expect(3, "settings: pass.", f"FastPay is switched off until v2. proxy: {CERTIFY} is off, read but not judged\n",
                    f"{CERTIFY} off\n")
        self.fastpay_on = True
        self.expect(1, "settings: pass.", f"FastPay payments: fail. proxy: {CERTIFY} is off")


class Settings(JudgeCase):
    def test_the_validator_at_fault_is_named(self):
        for state, reason in ((OFF, "is off"),
                              ({"state": "unknown", "length": 7}, "has a value the node does not know (7 characters)")):
            self.readings[3] = reading("validator-3", {**HEALTHY, SHARE: state})
            output = self.expect(1, f"settings: fail. validator-3: {SHARE} {reason}\n", "normal payments: pass.",
                                 "release check: failed\n")
            self.assertEqual(re.findall(r"validator-\d: ", output.split("release check")[0]), ["validator-3: "])
        self.readings[3] = reading("validator-3", {**HEALTHY, "--poll-ms": {"state": "off", "number": 100}})
        self.expect(1, "settings: fail. validator-3: --poll-ms is 100, not 250\n")
        self.readings[3] = reading("validator-3")
        self.readings[-1] = reading("proxy", {REFRESH: {"state": "unknown", "length": 3}, CERTIFY: ON})
        self.expect(1, f"settings: fail. proxy: {REFRESH} has a value the proxy does not know (3 characters)")

    def test_a_missing_setting_is_a_failure_even_when_the_process_is_new(self):
        self.readings[3] = reading("validator-3", {**HEALTHY, SHARE: OFF}, start=300)
        self.expect(1, f"settings: fail. validator-3: {SHARE} is off. validator-3: it started during or after")

    def test_a_gap_in_the_readings_is_not_measured(self):
        proxy = self.readings[-1]
        healthy = self.readings[:6]
        cases = {
            "validator-5: no reading": healthy[:5] + [proxy],
            "validator-0: 2 readings, one is needed. validator-5: no reading": healthy[:5] + [healthy[0], proxy],
            "validator-7: not in the topology": healthy + [reading("validator-7"), proxy],
            "proxy: no reading": healthy,
            "validator-5: its process could not be read": healthy[:5] + [{
                "schema": "release-speed-reading-v1", "process": "validator", "name": "validator-5",
                "unreadable": True}, proxy],
            "a validator without a readable name: its process could not be read": healthy + [{
                "schema": "release-speed-reading-v1", "process": "validator", "name": None, "unreadable": True}, proxy],
            f"validator-5: the reading does not have {RELAY}": healthy[:5] + [
                reading("validator-5", {k: v for k, v in HEALTHY.items() if k != RELAY}), proxy],
            "validator-5: it started after its reading": healthy[:5] + [
                reading("validator-5", start=-10, read=-20), proxy],
            "validator-5: it started during or after the payments": healthy[:5] + [
                reading("validator-5", start=60), proxy],
            "proxy: it started during or after the payments": healthy + [reading("proxy", start=-4.9)],
            "validator-5: it was read before the last payment, read it again": healthy[:5] + [
                reading("validator-5", read=147), proxy],
        }
        for reason, readings in cases.items():
            with self.subTest(reason):
                self.readings = readings
                self.expect(3, f"settings: not measured. {reason}\n", "normal payments: pass.")

    def test_two_proxies_both_count(self):
        self.readings.append(reading("proxy", {REFRESH: OFF, CERTIFY: ON}))
        self.expect(1, f"settings: fail. proxy: {REFRESH} is off")

    def test_settings_alone(self):
        self.payments = False
        self.expect(3, "settings: pass.", "normal payments: not measured. no payments were given\n")


class Payments(JudgeCase):
    def test_a_failed_payment_fails(self):
        self.rows[7] = payment(7, None, accepted=False)
        self.rows += [payment(50)]
        self.floors = []
        self.expect(1, "normal payments: fail. 1 of 51 payments failed", absent=("floor to add",))

    def test_120_percent_is_the_last_that_passes(self):
        self.rows = [payment(i, 1200.0) for i in range(50)]
        self.expect(3, "normal payments: pass.", "120.0% of the floor")
        # Nearest rank: the 25th of 50 decides, not the mean of the 25th and the 26th.
        self.rows = [payment(i, 1200.1 if i < 26 else 900.0) for i in range(50)]
        self.expect(1, "normal payments: fail.", "120.0% of the floor 1.000 s, more than 120%",
                    "release check: failed", absent=("floor to add",))
        self.rows = [payment(i, 1200.1 if i < 25 else 900.0) for i in range(50)]
        self.expect(3, "normal payments: pass.", "median 0.900 s")

    def test_a_gap_in_the_payments_is_not_measured(self):
        cases = {
            "49 different payments, 50 are needed": {"rows": self.rows[:49]},
            "49 different payments, 50 are needed. ": {"rows": self.rows[:49] + [self.rows[0]], "exact": False},
            "the payments are not listed by transaction ID": {
                "rows": [{**row, "id": str(i)} for i, row in enumerate(self.rows)]},
            "payments without a time: 1, and those are often the slow ones": {
                "rows": self.rows + [payment(50, None)]},
            "one payment has no known result yet, resume the run": {"pending": {"step": "normal-payment"}},
            "the run does not name its layout and the client's position": {
                "meta": {"layout": None, "client_position": None}},
            "the payments and the topology are not of the same network": {"meta": {"network": "another"}},
            "the payments and the topology are not of the same network ": {"meta": {"validators": 7}, "exact": False},
            "samples.jsonl and measurements.jsonl do not agree": {"meta": {"wait_ms": {"p50": 900.0}}},
            "samples.jsonl and measurements.jsonl do not agree ": {"meta": {"tries": 51}, "exact": False},
        }
        healthy = self.rows
        for reason, change in cases.items():
            with self.subTest(reason):
                self.rows, self.meta, self.pending = change.get("rows", healthy), change.get("meta", {}), change.get("pending")
                exact = change.get("exact", True)
                self.expect(3, f"normal payments: not measured. {reason.strip('. ')}" + ("\n" if exact else ""),
                            absent=("floor to add",))

    def test_a_payment_sent_again_counts_once(self):
        self.rows += [{**self.rows[0], "wait_ms": 1.0}]
        self.expect(3, "normal payments: pass. 51 payments, 50 different IDs")

    def test_only_the_same_layout_client_size_and_kind_is_a_floor(self):
        for other in ({"layout": "test-6"}, {"client_position": "far-away"}, {"validators": 25},
                      {"payment": "fast-payment"}):
            self.floors = [floor(**other)]
            self.expect(3, "normal payments: not measured. no floor for test-six, client beside-the-proxy, "
                           "6 validators. 50 payments, 50 different IDs", "floor to add: ")

    def test_the_first_series_becomes_the_floor_of_the_next(self):
        self.floors = []
        output = self.expect(3, "floor to add: ")
        offered = json.loads(re.search(r"^floor to add: (.*)$", output, re.MULTILINE)[1])
        self.assertEqual({k: offered[k] for k in ("median_ms", "payments", "provisional")},
                         {"median_ms": 1000.0, "payments": 50, "provisional": False})
        self.assertIn("release test, commit 1234567", offered["source"])
        self.floors = [offered]
        self.rows = [payment(100 + i, 1100.0) for i in range(50)]
        self.expect(3, "normal payments: pass.", "110.0% of the floor", absent=("floor to add",))
        self.rows = [payment(100 + i, 1300.0) for i in range(50)]
        self.expect(1, "normal payments: fail.", "130.0% of the floor")

    def test_no_floor_comes_from_a_run_with_a_setting_off(self):
        self.floors = []
        self.readings[0] = reading("validator-0", {**HEALTHY, SHARE: OFF})
        self.expect(1, "normal payments: not measured. no floor", absent=("floor to add",))

    def test_the_fastest_floor_counts_and_a_faster_run_replaces_it(self):
        self.floors = [floor(1500.0), floor(800.0)]
        self.expect(1, "125.0% of the floor 0.800 s")
        self.floors = [floor(1500.0)]
        self.expect(3, "normal payments: pass.", "66.7% of the floor", '"median_ms": 1000.0')

    def test_a_provisional_floor_counts_and_is_offered_a_replacement(self):
        self.floors = [floor(1000.0, provisional=True, payments=5)]
        self.expect(3, "normal payments: pass.", "100.0% of the provisional floor of 5 payments 1.000 s", "floor to add: ")
        self.floors[0]["median_ms"] = 800.0
        self.expect(1, "normal payments: fail.", "provisional floor of 5 payments", absent=("floor to add",))


class Inputs(JudgeCase):
    def test_a_file_that_cannot_be_used_stops_the_check(self):
        secret = secrets.token_hex(16)
        good = [self.write("topology.json", {"chain_id": "c", "peers": [{"node_id": "validator-0"}]}),
                self.write("ok.reading", reading("validator-0"))]
        run = self.root / "run"
        for name, row in (("state.json", {"next": 0}), ("samples.jsonl", payment(0)),
                          ("measurements.jsonl", summary([payment(0)]))):
            self.write(f"run/{name}", row)
        bad = {
            "x.reading": (good[0], self.write("x.reading", {"schema": secret})),
            "y.reading": (good[0], self.write("y.reading", reading("validator-0", {SHARE: {"state": secret}}))),
            "z.reading": (good[0], self.write("z.reading", reading(f"/{secret}"))),
            "n.reading": (good[0], self.write("n.reading", [secret])),
            "twice.json": (self.write("twice.json", {"chain_id": "c", "peers": [{"node_id": "a"}] * 2}), good[1]),
            "empty.json": (self.write("empty.json", {"chain_id": "c", "peers": []}), good[1]),
            "missing.json": (self.root / "missing.json", good[1]),
            "run": (good[0], good[1], "--payments", run),  # state.json does not say that nothing is pending
        }
        for name, (topology, row, *more) in bad.items():
            with self.subTest(name):
                result = subprocess.run([sys.executable, SCRIPT, "judge", "--topology", topology, *more, row],
                                        capture_output=True, text=True, check=False)
                self.assertEqual((result.returncode, result.stdout), (2, ""))
                self.assertTrue(result.stderr.startswith(f"release-speed-floor: {name}: "), result.stderr)
                self.assertNotIn(secret, result.stderr)
                self.assertNotIn("Traceback", result.stderr)

    def test_not_a_number_is_refused(self):
        module = load()
        for text in ("NaN", "Infinity", "-Infinity"):
            path = self.root / "run/samples.jsonl"
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps(payment(0)).replace("1000.0", text), encoding="utf-8")
            with self.assertRaises(module.Unusable):
                module.load(path, lines=True)


class ReadValues(unittest.TestCase):
    """Each value as send_path.rs, transport_session.rs, transport_runtime.rs, validator_loop.rs and server.js read it."""

    def test_values(self):
        module = load()
        on, off = "on", "off"
        expected = {
            SHARE: {None: off, b"session": on, b" session\n": on, b"\xc2\x85session": on, b"": off, b"  ": off,
                    b"Session": 7, b"\x1fsession": 8, b"\xef\xbb\xbfsession": 8, b"1": 1, b"signed": 6, b"\xff": 1},
            HELLO: {None: off, b"v1": off, b"v2": on, b"v2-only": on, b" v2": 3, b"V2": 2, b"": 0, b"\xff\xfe": 2},
            RELAY: {None: off, b"one-shot": off, b"session": on, b"session ": 8, b"": 0},
            "--poll-ms": {None: (off, 100), b"250": (on, 250), b"+250": (on, 250), b"0250": (on, 250),
                          b"100": (off, 100), b"0": 1, b"-250": 4, b"250ms": 5, b" 250": 4, b"1" * 30: 30,
                          b"18446744073709551616": 20, b"9" * 5000: 5000, "٢٥٠".encode(): 3},
            REFRESH: {None: off, b"": off, b" ": off, b"true": on, b" TRUE ": on, b"1": on, b"\xef\xbb\xbftrue": on,
                      b"false": off, b"0": off, b"False": off, b"yes": 3, b"on": 2, b"\xc2\x85true": 5},
        }
        expected[CERTIFY] = expected[REFRESH]
        rules = {rule["name"]: rule for rule in RULES["settings"]}
        for name, values in expected.items():
            for raw, want in values.items():
                with self.subTest(name=name, raw=raw):
                    state = module.setting_state(rules[name], raw)
                    if isinstance(want, int):
                        self.assertEqual(state, {"state": "unknown", "length": want})
                    elif isinstance(want, tuple):
                        self.assertEqual(state, {"state": want[0], "number": want[1]})
                    else:
                        self.assertEqual(state, {"state": want})

    def test_where_the_values_come_from(self):
        module = load()

        def states(environ: bytes, *arguments: bytes) -> dict:
            found = module.read_settings([r for r in RULES["settings"] if r["process"] == "validator"], environ, list(arguments))
            return {name: state.get("number", state["state"]) for name, state in found.items()}

        base = {SHARE: "off", ACCEPT: "off", HELLO: "off", RELAY: "off", "--poll-ms": 100}
        self.assertEqual(states(b""), base)
        # Sending copies over sessions also accepts them.
        self.assertEqual(states(f"{SHARE}=session\0{ACCEPT}=no\0".encode()), {**base, SHARE: "on", ACCEPT: "on"})
        self.assertEqual(states(f"{ACCEPT}=session\0".encode()), {**base, ACCEPT: "on"})
        # The first of two entries counts, for the environment and for the flag.
        self.assertEqual(states(f"{HELLO}=v2\0{HELLO}=v1\0X{RELAY}=session\0{RELAY}\0".encode()), {**base, HELLO: "on"})
        self.assertEqual(states(b"", b"--poll-ms", b"250", b"--poll-ms", b"9")["--poll-ms"], 250)
        self.assertEqual(states(b"--poll-ms=250\0", b"--poll-ms=250")["--poll-ms"], 100)
        self.assertEqual(states(b"", b"--x", b"--poll-ms")["--poll-ms"], 100)


@unittest.skipUnless(sys.platform == "linux", "needs /proc")
class ReadProcesses(unittest.TestCase):
    """`read` against real processes: a shell that waits on its input, started with the arguments of the real ones."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.name = f"validator-t{secrets.token_hex(4)}"
        self.token = secrets.token_hex(24)
        (self.root / "transport-validator-node").write_text("read x\n", encoding="utf-8")
        data = self.root / self.token / "data"
        data.mkdir(parents=True)
        (data / "node_state.json").write_text(
            json.dumps({"node_id": self.name, "status": self.token}) + "\npftmac1:" + "ab" * 48 + "\n", encoding="utf-8")
        proxy = self.root / self.token / "proxy"
        proxy.mkdir()
        (proxy / "server.js").write_text(f"read x # {self.token}\n", encoding="utf-8")
        (proxy / "package.json").write_text('{"name": "postfiat-wallet-proxy"}', encoding="utf-8")
        self.proxy_sha256 = hashlib.sha256((proxy / "server.js").read_bytes()).hexdigest()

    def start(self, arguments: list[str], env: dict[str, str]) -> subprocess.Popen:
        process = subprocess.Popen(arguments, executable="/bin/sh", cwd=self.root, env=env, stdin=subprocess.PIPE)
        self.addCleanup(process.wait)
        self.addCleanup(process.stdin.close)
        deadline = time.monotonic() + 10
        while Path(f"/proc/{process.pid}/cmdline").read_bytes().split(b"\0")[0] != arguments[0].encode():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)
        return process

    def validator(self, env: dict[str, str], *flags: str, data: str | None = None) -> subprocess.Popen:
        return self.start(["postfiat-node", "transport-validator-node", "--key-file", f"/{self.token}/key", "--data-dir",
                           data or f"{self.token}/data", *flags], env)

    def proxy(self, env: dict[str, str]) -> subprocess.Popen:
        return self.start(["node", f"{self.root}/{self.token}/proxy/server.js"], env)

    def read(self) -> tuple[list[dict], str]:
        """This test's own processes, and everything that was printed."""
        result = subprocess.run([sys.executable, str(SCRIPT), "read"], capture_output=True, text=True, check=False)
        rows = [json.loads(line) for line in result.stdout.splitlines()]
        return [r for r in rows if r["name"] == self.name or r.get("program_sha256") == self.proxy_sha256], (
            result.stdout + result.stderr)

    def test_settings_of_running_processes(self):
        self.validator({SHARE: "session", ACCEPT: "session", HELLO: "v2-only", RELAY: "one-shot"}, "--poll-ms", "250")
        self.proxy({REFRESH: "TRUE", CERTIFY: "0"})
        rows, _ = self.read()
        validator, proxy = rows
        self.assertEqual(validator["settings"], {**HEALTHY, RELAY: OFF})
        self.assertEqual(proxy["settings"], {REFRESH: ON, CERTIFY: OFF})
        self.assertEqual(validator["program_sha256"], hashlib.sha256(Path("/bin/sh").read_bytes()).hexdigest())
        self.assertEqual(list(validator), list(reading("validator-0")))
        started, taken = (datetime.fromisoformat(validator[k].replace("Z", "+00:00")).timestamp()
                          for k in ("started_at", "read_at"))
        self.assertLess(abs(taken - time.time()), 30)
        self.assertTrue(-0.1 <= taken - started < 30, taken - started)

    def test_nothing_else_of_a_process_is_printed(self):
        """The proxy's environment holds access tokens, and a validator's arguments hold key paths."""
        hidden = {"WALLET_PROXY_API_TOKEN": self.token, "WALLET_PROXY_API_TOKENS_JSON": json.dumps({self.token: "op"}),
                  f"X_{self.token}": "1"}
        self.validator({**hidden, SHARE: self.token, HELLO: f"v2{self.token}"}, "--poll-ms", self.token)
        self.proxy({**hidden, REFRESH: self.token})
        rows, printed = self.read()
        self.assertEqual(rows[0]["settings"][SHARE], {"state": "unknown", "length": 48})
        self.assertEqual(rows[0]["settings"]["--poll-ms"], {"state": "unknown", "length": 48})
        self.assertEqual(rows[1]["settings"], {REFRESH: {"state": "unknown", "length": 48}, CERTIFY: OFF})
        for secret in (self.token, "WALLET_PROXY", "node_state", "--key-file", "--data-dir", str(self.root)):
            self.assertNotIn(secret, printed)

    def test_an_unexpected_error_does_not_print_its_text(self):
        module = load()
        for error in (RuntimeError, KeyError, UnicodeError):
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(module, "read", side_effect=error(self.token)), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(module.main(["read"]), 2)
            self.assertEqual((out.getvalue(), err.getvalue()), ("", f"release-speed-floor: stopped by {error.__name__}\n"))

    def test_only_the_block_loop_and_the_wallet_proxy_are_read(self):
        for command in ("transport-validator-serve", "rpc-serve"):
            (self.root / command).write_text("read x\n", encoding="utf-8")
            self.start(["postfiat-node", command, "--data-dir", f"{self.token}/data"], {})
        (self.root / self.token / "proxy/package.json").write_text('{"name": "another-server"}', encoding="utf-8")
        self.proxy({REFRESH: "true"})
        self.assertEqual(self.read()[0], [])

    def fake_proc(self, **files: str) -> tuple[int, list[dict], str]:
        """One process 41 in a made-up /proc, for what a test cannot do to a real one."""
        module = load()
        process = self.root / "proc/41"
        process.mkdir(parents=True, exist_ok=True)
        ticks = " ".join(["S"] + ["0"] * 18 + ["500"])
        for name, text in {"cmdline": f"postfiat-node\0transport-validator-node\0--data-dir\0{self.token}/data\0",
                           "environ": "", "exe": "program", "stat": f"41 (a) b) {ticks}", **files}.items():
            (process / name).write_text(text, encoding="utf-8")
        for link in ("root", "cwd"):
            if not (process / link).exists():
                (process / link).symlink_to("/" if link == "root" else self.root)
        (self.root / "proc/uptime").write_text("1000.00 0.00\n", encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(module, "PROC", self.root / "proc"), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = module.main(["read"])
        return code, [json.loads(line) for line in out.getvalue().splitlines()], err.getvalue()

    def test_a_process_that_cannot_be_read_is_reported(self):
        code, (row,), _ = self.fake_proc()
        self.assertEqual((code, row["name"], row["settings"]["--poll-ms"]), (0, self.name, {"state": "off", "number": 100}))
        age = datetime.fromisoformat(row["read_at"].replace("Z", "+00:00")) - datetime.fromisoformat(
            row["started_at"].replace("Z", "+00:00"))
        self.assertAlmostEqual(age.total_seconds(), 1000 - 500 / os.sysconf("SC_CLK_TCK"), delta=0.01)
        (self.root / "proc/41/environ").unlink()
        (self.root / "proc/41/environ").mkdir()  # no file to read, as for another user
        with mock.patch.object(Path, "write_text", autospec=True, side_effect=lambda path, text, **k: path.name == "environ"
                               or path.write_bytes(text.encode())):
            code, rows, err = self.fake_proc()
        self.assertEqual((code, rows), (1, [{"schema": "release-speed-reading-v1", "process": "validator",
                                             "name": self.name, "unreadable": True}]))
        self.assertIn("1 of 1 processes could not be read", err)

    def test_a_name_that_is_no_validator_name_is_not_printed(self):
        (self.root / self.token / "data/node_state.json").write_text(json.dumps({"node_id": f"a {self.token}"}), encoding="utf-8")
        code, rows, err = self.fake_proc()
        self.assertEqual((code, rows[0]["name"], rows[0]["unreadable"]), (1, None, True))
        self.assertNotIn(self.token, json.dumps(rows) + err)

    def test_no_process_is_an_error(self):
        code, rows, err = self.fake_proc(cmdline="postfiat-node\0rpc-serve\0")
        self.assertEqual((code, rows, err), (1, [], "release-speed-floor: no validator and no wallet proxy runs here\n"))


class DataFile(unittest.TestCase):
    """The data file is a copy of the two tables of rule R4."""

    @staticmethod
    def table(heading: str) -> list[list[str]]:
        rows = SPEC.split(heading, 1)[1].lstrip("\n").splitlines()
        rows = rows[1:rows.index("") if "" in rows else None]
        return [[cell.strip() for cell in row.strip("|").split("|")] for row in rows]

    def test_floors(self):
        written = []
        layout = ""
        for place, payment_kind, median, source in self.table("| Layout | Payment | Best median | Source |"):
            layout = layout if place == "Same" else place
            samples = re.search(r"\((\w+) samples\)", median)[1]
            written.append((layout, {"Normal (L1)": "normal-payment", "FastPay (APPLY)": "fast-payment"}[payment_kind],
                            float(median.split()[0]) * 1000, {"five": 5, "ten": 10}.get(samples) or int(samples)))
        self.assertEqual(len(written), 4)
        self.assertEqual(sorted(written), sorted(
            (f["in_the_rule"], f["payment"], float(f["median_ms"]), f["payments"]) for f in RULES["floors"]))
        for row in RULES["floors"]:
            self.assertEqual(row["provisional"], row["payments"] < RULES["payments_needed"])
            self.assertTrue((ROOT / row["source"].split(",")[0]).is_file())

    def test_settings(self):
        written = {setting for _, cell in self.table("| Process | Required setting |") for setting in re.findall(r"`([^`]+)`", cell)}
        ours = {f"{r['name']} {r['on'][0]}" if r["name"].startswith("--") else f"{r['name']}={r.get('on', ['true'])[0]}"
                for r in RULES["settings"]}
        self.assertEqual(written, ours)
        self.assertIn("at least 50 different normal payments and 50 different FastPay payments", SPEC)
        self.assertIn("no more than 20% above the best earlier median", SPEC)
        self.assertEqual((RULES["payments_needed"], RULES["slower_allowed_percent"]), (50, 20))
        for rule in [*RULES["settings"], RULES["fastpay"]]:
            self.assertTrue((ROOT / rule["source"].split(",")[0]).is_file(), rule["source"])


if __name__ == "__main__":
    unittest.main()
