//! Runs the export proof programs' own check on a file the node printed.
//! `ExportProofInput::verify` is the whole body of the V2 program
//! (programs/pftl-uniswap-receipt-v2/src/main.rs).
use postfiat_pftl_uniswap_proofs::{
    v2::ExportProofInput, verify_pftl_uniswap_receipt_witness_v1, PftlUniswapReceiptProofWitnessV1,
};

fn main() {
    for path in std::env::args().skip(1) {
        let text = std::fs::read_to_string(&path).expect("read");
        let result = if text.contains("\"proof_kind\"") {
            serde_json::from_str::<ExportProofInput>(&text)
                .map_err(|error| error.to_string())
                .and_then(|input| input.verify())
        } else {
            serde_json::from_str::<PftlUniswapReceiptProofWitnessV1>(&text)
                .map_err(|error| error.to_string())
                .and_then(|witness| verify_pftl_uniswap_receipt_witness_v1(&witness))
                .map(|values| values.abi_encode())
        };
        let name = path.rsplit('/').next().unwrap();
        match result {
            Ok(bytes) => println!("{name}: accepted, {} public bytes", bytes.len()),
            Err(error) => println!("{name}: refused, {error}"),
        }
    }
}
