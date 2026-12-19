#!/usr/bin/env bash
# Usage: review-797-check.sh LABEL EXPECTED_VOTES FILE
# Finds the REVIEW797 line for LABEL, recomputes the fee-schedule-v1 Section 3.4 minimum 1 + ceil(bytes/512) + 16*V + 10
# from its bytes and votes (integer shell arithmetic, independent of the Rust), and fails unless the signed fee, the
# test's own formula, the receipt's minimum_fee and fee_burned all equal it and the filing was accepted.
set -euo pipefail
label="$1"; want_votes="$2"; file="$3"
line=$(grep -F "REVIEW797 $label bytes=" "$file")
echo "$line"
read -r bytes votes signed formula minimum burned accepted < <(echo "$line" | sed -E 's/^REVIEW797 [^ ]+ bytes=([0-9]+) votes=([0-9]+) signed_fee=([0-9]+) formula=([0-9]+) minimum_fee=([0-9]+) fee_burned=([0-9]+) accepted=(true|false)$/\1 \2 \3 \4 \5 \6 \7/')
calc=$(( 1 + (bytes + 511) / 512 + 16 * votes + 10 ))
echo "independent: 1 + ceil($bytes/512) + 16*$votes + 10 = 1 + $(( (bytes + 511) / 512 )) + $(( 16 * votes )) + 10 = $calc"
test "$votes" = "$want_votes"
test "$accepted" = "true"
test "$signed" = "$calc" && test "$formula" = "$calc" && test "$minimum" = "$calc" && test "$burned" = "$calc"
echo "OK: signed $signed == schedule $calc == minimum_fee $minimum == fee_burned $burned"