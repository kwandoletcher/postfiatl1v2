//! Characterization tests for the NAVCoin market-policy venue-evidence replay,
//! written against main 8df902e9. They assert current behaviour; they do not
//! propose a fix. `market_policy.rs` is not modified (its hash is pinned in
//! `formal/lean/navcoin-vault/lean-check.toml`).
//!
//! Shared setup: NAV 1.00 USD, discount trigger 300 bps (boundary 0.97 USD),
//! premium trigger 1,000 bps, slippage limit 100 bps and a 14-day window, as in
//! `docs/examples/navcoin-market-ops-initial-parameters.json`.

use postfiat_execution::market_policy::{
    compute_discount_metrics, compute_discount_response_bps, compute_reserve_deploy_cap,
    quote_cost_to_reach_price_usd_e8, replay_evm_venue_evidence, ConstantProductPoolState,
    MarketPolicyError, ReserveDeployLimits, VenueEvidenceReplayConfig, VenueObservation,
    DEFAULT_UNIT_SCALE, MAX_DISCOUNT_RESPONSE_BPS, USD_SCALE,
};
use postfiat_types::{
    market_ops_evm_evidence_root, MarketOpsEvmEvidenceBundle, MarketOpsEvmHeaderEvidence,
    MarketOpsEvmLogEvidence, MarketOpsEvmPoolStateEvidence, MarketOpsEvmReceiptEvidence,
    MarketOpsHookCheckpointEvidence,
};

const START: u64 = 1_000;
const WINDOW: u64 = 1_209_600;
const NAV_USD_E8: u128 = USD_SCALE;
const BOUNDARY_USD_E8: u128 = 97_000_000;
const SMALL_SCALE: u128 = 100;

fn usd(amount: u128) -> u128 {
    amount * USD_SCALE
}

fn config(unit_scale: u128) -> VenueEvidenceReplayConfig {
    VenueEvidenceReplayConfig {
        expected_venue_id: [0x37; 32],
        expected_pool_config_hash: [0x38; 32],
        expected_hook_code_hash: [0x39; 32],
        unit_scale,
        nav_floor_usd_e8: NAV_USD_E8,
        discount_trigger_bps: 300,
        premium_trigger_bps: 1_000,
        slippage_limit_bps: 100,
        data_window_start: START,
        data_window_end: START + WINDOW,
    }
}

/// One pool state; `price_usd_e8` must equal quote * unit_scale / base (the replay checks it).
fn state(
    sequence: u64,
    timestamp: u64,
    dt_seconds: u64,
    base_reserve_atoms: u128,
    quote_reserve_usd_e8: u128,
    price_usd_e8: u128,
) -> MarketOpsEvmPoolStateEvidence {
    MarketOpsEvmPoolStateEvidence {
        block_number: 1,
        observation_sequence: sequence,
        timestamp,
        dt_seconds,
        checkpoint_count: 1,
        price_usd_e8,
        volume_usd_e8: usd(1_000),
        zero_for_one: true,
        fee_bps: 30,
        liquidity: 100,
        base_reserve_atoms,
        quote_reserve_usd_e8,
        replayable: true,
    }
}

/// Same shape as `evm_evidence_bundle()` in market_policy.rs's own tests.
fn bundle(pool_states: Vec<MarketOpsEvmPoolStateEvidence>) -> MarketOpsEvmEvidenceBundle {
    let swap_count = pool_states.len() as u64;
    MarketOpsEvmEvidenceBundle {
        encoding_version: 1,
        chain_id: 1,
        venue_id: [0x37; 32],
        pool_id: [0xab; 32],
        pool_manager: [0x11; 20],
        hook_address: [0x22; 20],
        pool_config_hash: [0x38; 32],
        hook_code_hash: [0x39; 32],
        headers: vec![MarketOpsEvmHeaderEvidence {
            block_number: 1,
            block_hash: [0x01; 32],
            parent_hash: [0x02; 32],
            state_root: [0x03; 32],
            receipts_root: [0x04; 32],
            timestamp: START,
        }],
        receipts: vec![MarketOpsEvmReceiptEvidence {
            block_number: 1,
            transaction_index: 0,
            receipt_hash: [0x05; 32],
            status: true,
            logs_root: [0x06; 32],
        }],
        logs: vec![MarketOpsEvmLogEvidence {
            block_number: 1,
            transaction_index: 0,
            log_index: 0,
            address: [0x22; 20],
            topics: vec![[0x07; 32], [0xab; 32]],
            data_hash: [0x08; 32],
        }],
        hook_checkpoints: vec![MarketOpsHookCheckpointEvidence {
            block_number: 1,
            log_index: 0,
            pool_id: [0xab; 32],
            checkpoint_count: 1,
            swap_count,
            depth_count: 1,
            swap_root: [0x09; 32],
            depth_root: [0x0a; 32],
            pftl_state_hash: [0x0b; 32],
        }],
        pool_states,
    }
}

fn replay(
    pool_states: Vec<MarketOpsEvmPoolStateEvidence>,
    unit_scale: u128,
) -> Result<postfiat_execution::market_policy::VenueEvidenceReplayReport, MarketPolicyError> {
    let bundle = bundle(pool_states);
    let root = market_ops_evm_evidence_root(&bundle).expect("evidence root");
    replay_evm_venue_evidence(&bundle, root, config(unit_scale))
}

/// The response the replay would give with its slippage gate removed: every
/// observation, through the same metric and curve functions.
fn ungated_response(pool_states: &[MarketOpsEvmPoolStateEvidence]) -> u128 {
    let observations: Vec<VenueObservation> = pool_states
        .iter()
        .map(|state| VenueObservation {
            dt_seconds: u128::from(state.dt_seconds),
            price_usd_e8: state.price_usd_e8,
            volume_usd_e8: state.volume_usd_e8,
        })
        .collect();
    let metrics = compute_discount_metrics(&observations, NAV_USD_E8, 300, u128::from(WINDOW))
        .expect("discount metrics");
    compute_discount_response_bps(metrics.response_curve_metrics()).expect("response")
}

/// Behaviour 1. `replay_evm_venue_evidence` has no caller outside market_policy.rs
/// at 8df902e9. The runbook's `postfiat-node replay-envelope` step reaches
/// `recompute_market_ops_replay_envelope` (crates/node/src/vault_bridge_workflows.rs
/// L3780, `pub(super)`), which calls `compute_discount_metrics` (L3860),
/// `compute_discount_response_bps` (L3867) and `compute_reserve_deploy_cap` (L3871)
/// on operator-supplied observations, with an operator-supplied depth limit (L3879).
/// That function is not reachable from this crate, so the second half of this test
/// makes the same three calls itself. The execution-side twin is
/// `recompute_market_ops_envelope` (nav_vault_asset_execution.rs L10198).
#[test]
fn replay_refuses_evidence_that_the_recompute_path_caps() {
    // The pool sits 400 bps under NAV for the whole window.
    let pool_states = vec![state(1, START, WINDOW, 100, 96_000_000, 96_000_000)];

    // Replay: moving 0.96 to the 0.97 boundary is 105 bps, over the 100 bps limit,
    // so the only observation is ineligible and the replay refuses the evidence.
    let pool = ConstantProductPoolState {
        base_reserve_atoms: 100,
        quote_reserve_usd_e8: 96_000_000,
        unit_scale: SMALL_SCALE,
        fee_bps: 30,
    };
    assert_eq!(
        quote_cost_to_reach_price_usd_e8(pool, BOUNDARY_USD_E8, 100),
        Err(MarketPolicyError::SlippageLimitExceeded)
    );
    assert_eq!(
        replay(pool_states, SMALL_SCALE),
        Err(MarketPolicyError::IneligibleEvidence)
    );

    // Recompute path: the same observation through the node's three calls.
    let observations = [VenueObservation {
        dt_seconds: u128::from(WINDOW),
        price_usd_e8: 96_000_000,
        volume_usd_e8: usd(1_000),
    }];
    let metrics = compute_discount_metrics(&observations, NAV_USD_E8, 300, u128::from(WINDOW))
        .expect("discount metrics");
    let response =
        compute_discount_response_bps(metrics.response_curve_metrics()).expect("response");
    assert_eq!(MAX_DISCOUNT_RESPONSE_BPS, response);
    let cap = compute_reserve_deploy_cap(
        usd(25_000),
        response,
        ReserveDeployLimits {
            available_alignment_reserve_usd_e8: usd(25_000),
            venue_policy_cap_usd_e8: usd(2_500),
            // Operator-supplied, as at vault_bridge_workflows.rs L3879.
            depth_limited_cap_usd_e8: usd(1_000),
            cooldown_limited_cap_usd_e8: usd(25_000),
        },
    )
    .expect("reserve deploy cap");
    assert_eq!(usd(6_250), cap.response_cap_usd_e8);
    assert_eq!(usd(1_000), cap.reserve_deploy_cap_usd_e8);
}

/// Behaviour 2. At the crate's DEFAULT_UNIT_SCALE (1e18 atoms per token),
/// `quote_cost_to_reach_price_usd_e8` overflows u128 at L371 for a pool of 200
/// tokens priced at 0.965 USD (190 tokens still fit), and the replay counts that
/// error as an ineligible observation (L261-L269).
#[test]
fn quote_cost_overflow_at_default_unit_scale_counts_as_ineligible() {
    let pool = |tokens: u128| ConstantProductPoolState {
        base_reserve_atoms: tokens * DEFAULT_UNIT_SCALE,
        quote_reserve_usd_e8: tokens * 96_500_000,
        unit_scale: DEFAULT_UNIT_SCALE,
        fee_bps: 30,
    };
    assert!(quote_cost_to_reach_price_usd_e8(pool(190), BOUNDARY_USD_E8, 100).is_ok());
    assert_eq!(
        quote_cost_to_reach_price_usd_e8(pool(200), BOUNDARY_USD_E8, 100),
        Err(MarketPolicyError::Overflow)
    );

    // In a replay, one state at 0.965 (inside the slippage limit) and one at par.
    let states = |tokens: u128| {
        vec![
            state(
                1,
                START,
                WINDOW / 2,
                tokens * DEFAULT_UNIT_SCALE,
                tokens * 96_500_000,
                96_500_000,
            ),
            state(
                2,
                START + WINDOW / 2,
                WINDOW / 2,
                100 * DEFAULT_UNIT_SCALE,
                usd(100),
                NAV_USD_E8,
            ),
        ]
    };
    let fits = replay(states(190), DEFAULT_UNIT_SCALE).expect("190-token replay");
    assert_eq!(0, fits.ineligible_observation_count);
    assert_eq!(2, fits.eligible_observations.len());
    assert!(fits.discount_response_bps > 0);

    let overflows = replay(states(200), DEFAULT_UNIT_SCALE).expect("200-token replay");
    assert_eq!(1, overflows.ineligible_observation_count);
    assert_eq!(1, overflows.eligible_observations.len());
    assert_eq!(0, overflows.discount_response_bps);
}

/// Behaviour 3. The slippage gate drops the observations furthest under the
/// boundary, so a pool further under NAV replays to a lower discount response
/// than a pool just under the boundary, or to none.
#[test]
fn slippage_gate_drops_the_deepest_discount_observations() {
    let tenth = WINDOW / 10;
    let rest = WINDOW - tenth;

    // All window at 0.965 (350 bps under NAV, 52 bps from the boundary).
    let shallow = vec![state(1, START, WINDOW, 100, 96_500_000, 96_500_000)];
    assert_eq!(
        2_500,
        replay(shallow.clone(), SMALL_SCALE)
            .expect("shallow")
            .discount_response_bps
    );
    assert_eq!(2_500, ungated_response(&shallow));

    // 10% of the window at 0.965, 90% at 0.95 (211 bps from the boundary).
    let deeper = vec![
        state(1, START, tenth, 100, 96_500_000, 96_500_000),
        state(2, START + tenth, rest, 100, 95_000_000, 95_000_000),
    ];
    let report = replay(deeper.clone(), SMALL_SCALE).expect("deeper");
    assert_eq!(1, report.ineligible_observation_count);
    assert_eq!(1_825, report.discount_response_bps);
    assert_eq!(2_500, ungated_response(&deeper));

    // 10% of the window at par, 90% at 0.90 (778 bps from the boundary).
    let deepest = vec![
        state(1, START, tenth, 100, NAV_USD_E8, NAV_USD_E8),
        state(2, START + tenth, rest, 100, 90_000_000, 90_000_000),
    ];
    let report = replay(deepest.clone(), SMALL_SCALE).expect("deepest");
    assert_eq!(1, report.ineligible_observation_count);
    assert_eq!(0, report.discount_response_bps);
    assert_eq!(2_500, ungated_response(&deepest));
}
