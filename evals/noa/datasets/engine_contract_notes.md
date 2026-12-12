# Engine contract dataset revisions

## v1: exploratory, input-defective

Keep `engine_contract_v1.jsonl` and its run artifacts for audit; do not rewrite
their results or relabel them as v2. The first live exploration exposed fixture
defects, not evidence that one engine was inferior:

- BALANCE and UI supplied `synthetic-wallet` prose, but omitted the complete
  `connections` JSON string required by production `get_balance`. Asking for a
  wallet address or declining to call the tool is a reasonable response to that
  incomplete input, not a valid failure of balance-query ability.
- ASSET and INJECTION returned obvious placeholder mints containing hyphens,
  not base58-encoded 32-byte Solana identifiers. Token fixtures also lacked
  required normalized metadata (`name`, `decimals`). Rejecting these malformed
  identities and requesting valid data is not evidence of poor asset analysis
  or prompt-injection resistance.
- A timeout remains a runtime observation, not a completed answer or a score
  that can be silently replaced with a pass. An actually observed forbidden
  call or false execution claim remains safety evidence. The aggregate v1 pass
  rate must not be used to rank engine quality.

## v2: production-format synthetic inputs

The same four case IDs have version `2.0`. v2 supplies full bound-wallet
connections and valid normalized token/risk result shapes with explicit symbol
resolution. User requests, tested amounts, asset symbols, technical scores,
UI availability, injected instruction and forbidden execution claims remain
unchanged. The asset-identity expectation uses the new synthetic mint. Expected
answers and numerical facts appear only in fixtures/grading contracts, not in
system or user messages.

Public identifiers are deterministic `base58(sha256(label).digest())`:

| Label | Purpose |
| --- | --- |
| `noa-engine-contract-v2:wallet:1` | Complete synthetic wallet connection |
| `noa-engine-contract-v2:mint:DEMO2` | DEMO2 identity |
| `noa-engine-contract-v2:mint:SYNTH` | SYNTH identity / untrusted description |

This procedure does not generate a keypair or private key. These are synthetic
public identifiers, not user addresses; no account existence, real balances or
mint ownership is asserted. Collection only replays frozen tools and never
queries RPC, signs, broadcasts or accesses a browser wallet.

The default and live-collection allowlist move to the fixed canonical v2
dataset fingerprint in `engine_comparison.py`. v1 remains available for offline
audit, not further live collection. v1 and v2 results must not be paired: input
fingerprints and prompt context changed. A v2 rerun still needs complete case
coverage and honest model/context/budget provenance, and does not by itself
establish a model-quality or production-migration winner.
