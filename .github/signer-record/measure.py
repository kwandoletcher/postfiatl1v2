"""Add a throwaway test that prints the size of `lanes.wal` for one settled payment."""
from pathlib import Path
f = Path("crates/node/src/validator_signer_guard/tests.rs")
s = f.read_text()
at = "    /// Dropping an order's entries once its recovery window has closed lets"
assert s.count(at) == 1
f.write_text(s.replace(at, '''    #[test]
    fn measure_record_size() {
        let d = Directory::new();
        let guard = d.open(true);
        let order = order(&"a".repeat(96), 1, "alice");
        let lock = order.recovery.lock_id.clone();
        let digest = postfiat_execution::fastpay_transfer_order_digest_v3(&order);
        let size = || std::fs::metadata(d.state().join("lanes.wal")).unwrap().len();
        vote(&guard, &order).unwrap();
        sign_ack(&guard, &ack(&lock, &digest, 'c')).unwrap();
        let decision = types::FastPayRecoveryDecisionV1::Confirmed {
            order_digest: digest,
            certificate_digest: "c".repeat(96),
        };
        sign_status(&guard, &status(&lock, Some(decision), 9)).unwrap();
        let all = size();
        drop(guard);
        compact_lanes(&d.state(), |key, _| key.starts_with("input|"));
        println!("SIZE one settled one-input payment: {all} bytes, input entry only: {} bytes", size());
    }

''' + at))
