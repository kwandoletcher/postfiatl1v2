"""Read the envelopes that matrix.js built with the Python opener. Signatures are checked with a second
ML-DSA-65 implementation. The SDK takes decapsulation as a callback, so the shared secret comes from the file."""
import json
import sys

sys.path.insert(0, sys.argv[1])
from dilithium_py.ml_dsa import ML_DSA_65
from postfiat_rpc import message_protocol as mp

doc = json.load(open(sys.argv[2]))
for c in doc["cases"]:
    try:
        opened = mp.open_envelope(
            bytes.fromhex(c["envelope"]),
            verify_signature_fn=lambda preimage, sig, pk: ML_DSA_65.verify(pk, preimage, sig),
            recipient_key_id=bytes.fromhex(doc["keyId"]),
            xwing_decap_fn=lambda ct: bytes.fromhex(c["secret"]),
        )
        out = "opened" if opened.plaintext_body == b"hello" else "garbled"
    except mp.MessageProtocolError:
        out = "refused"
    wrap = "-" if c["wrapSuite"] is None else c["wrapSuite"]
    print(c["visibility"], c["headerSuite"], wrap, "unbound" if c["unbound"] else "normal", out)
