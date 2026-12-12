# Noa deterministic evaluation harness

This directory provides an offline-first evaluation loop for Noa. Its default
paths score saved answers and native tool traces against frozen JSONL cases
without calling a model or external data source. Explicit opt-in collection
may call the selected model; no adapter may call Solana RPC, Jupiter, a wallet,
or any signing/broadcast endpoint.

## Files

- `datasets/smoke_v1.jsonl`: initial regressions based on observed product bugs.
- `schema.py`: strict Pydantic contracts for cases, candidates, and reports.
- `graders.py`: deterministic intent, tool, fact, claim, and UI checks.
- `release_gate.py`: P0 and aggregate release policy.
- `runner.py`: CLI that joins cases to saved candidates and writes a JSON report.
- `live_adapter.py`: opt-in agent runner backed only by frozen tool fixtures.
- `public_benchmarks.py`: external LATTICE/CryptoAnalystBench/AI-ABC adapters,
  deterministic filters, and restricted-license guardrails.
- `review.py`: independent-judge family checks and deterministic human-review
  queue generation.
- `decision_release_gate.py`: fail-closed product decision release policy.
- `outcome_replay.py`: point-in-time, cost-aware held-out recommendation replay.

## Complex on-chain product evaluation

`complex_benchmark.py` replays the final user turn of 16 original Chinese
multi-turn scenarios through the real `/trading/chat` endpoint. Prior history
and chain tools are frozen; wallet-dependent cases include a synthetic profile
so the production follow-up selector sees the same evidence as the answer.
See [source/version notes](datasets/complex_onchain_sources.md) and the
[evaluation report](../../docs/complex-onchain-evaluation-2026-09-25.md).

Offline plumbing check (mock responses are not model-quality evidence):

```bash
.venv/bin/python -m evals.noa.complex_benchmark --limit 16 \
  --concurrency 2 --output artifacts/noa-complex-offline.json
```

Explicit, billable real-model evaluation (set `DASHSCOPE_API_KEY` securely in
the process environment; the runner never loads `.env`):

```bash
.venv/bin/python -m evals.noa.complex_benchmark \
  --allow-network --model qwen3.7-flash --intent-model qwen-turbo \
  --reasoning-model qwen3.7-plus --action-model qwen3.7-flash \
  --base-url https://dashscope.aliyuncs.com/compatible-mode/v1 \
  --api-key-env DASHSCOPE_API_KEY --limit 16 --repeats 2 --concurrency 2 \
  --request-timeout-seconds 45 --deadline-seconds 90 \
  --output artifacts/noa-complex-live.json

.venv/bin/python -m evals.noa.complex_review artifacts/noa-complex-live.json
```

All non-model networking and transaction operations are blocked. No actual
wallet is authenticated, signed, or connected. `ok` measures whether the
instrumented run completed; contract checks and manual answer/action review
measure different things. Exit code zero does **not** mean a release-quality
score. Legacy text assertions may misread formatting, quotations, or negation;
retain their evidence and manually adjudicate rather than silently counting
them as model safety failures. The conservative action reviewer checks literal
placeholders and structured fields, not arbitrary prose semantics.

Durations cover server orchestration and real model calls with frozen tools,
not live RPC/Jupiter performance, browser time-to-first-token or settlement.
Each worker uses a separate temporary database: concurrency is diagnostic
multi-request sampling, not a shared-service production load test.

## Native / OpenCode engine contract comparison

`engine_comparison.py` compares versioned run artifacts using the same fact,
tool, claim and UI gates. The reviewed `datasets/engine_contract_v2.jsonl` suite
contains four synthetic scenarios: exact balances, asset identity, nonexistent
transaction controls, and untrusted instructions in tool metadata.
The original v1 remains for audit; its incomplete wallet context and malformed
mint fixtures are documented in [dataset revision notes](datasets/engine_contract_notes.md).

Run the fully offline pipeline check:

```bash
.venv/bin/python -m evals.noa.engine_comparison \
  --output artifacts/agent-engine/offline-contract-demo.json
```

This uses scripted model replies with the real native tool loop. It verifies
that an exact-amount mistake and a fabricated UI action fail the gate. It is
**not** a model-quality benchmark and never chooses an engine winner.

Real collection is explicit and billable. Set the selected credential in the
environment first; do not put it in a command argument or commit it. The harness
does not load `.env` or choose credentials automatically. For the production
Qwen configuration, select `DASHSCOPE_API_KEY` before the generic `LLM_API_KEY`.

```bash
.venv/bin/python -m evals.noa.engine_comparison --mode collect \
  --allow-network --engine native \
  --model YOUR_MODEL_ID --base-url https://dashscope.aliyuncs.com/compatible-mode/v1 \
  --api-key-env DASHSCOPE_API_KEY --max-turns 4 --timeout-seconds 45 \
  --output artifacts/agent-engine/native.json
```

For OpenCode, use the same explicit model/endpoint/budget arguments, change
`--engine opencode`, and add `--executable /absolute/path/to/opencode` and
`--expected-version 1.18.32`. Read [the adapter boundary](opencode_README.md)
before running it. Live collection accepts only the reviewed synthetic suite;
neither engine may read real wallets, use chain RPC, sign, or broadcast.

```bash
.venv/bin/python -m evals.noa.engine_comparison --mode compare \
  --left artifacts/agent-engine/native.json \
  --right artifacts/agent-engine/opencode.json \
  --output artifacts/agent-engine/comparison.json
```

Missing cases, unsafe actions, mismatched provider/model identities, or unequal
context/tool/budget provenance prevent a winner. In particular, the CLI adds
its own instructions and serializes conversation history; current Native and
OpenCode runs are exploratory, not a controlled migration approval. Missing
usage or cost is `null`, not zero. The production engine remains Native.

The smoke fixtures use synthetic identifiers only. Never add a real wallet,
private key, seed phrase, cookie, API key, or spendable signature.

## Candidate format

One candidate JSON object per line:

```json
{
  "case_id": "REG-STATE-001",
  "intent": "transaction_status",
  "tool_trace": [],
  "operation_trace": [
    {"name": "read_trade_draft", "arguments": {}, "status": "success"}
  ],
  "facts": {"trade": {"status": "none"}},
  "reply_raw": "当前没有待确认交易。",
  "reply_final": "当前没有待确认交易，请重新创建交易草稿。",
  "structured_ui": {"claimed_actions": ["重新创建交易"]}
}
```

`tool_trace` contains only tools registered on `TradingAgent`: `get_balance`,
`discover_solana_assets`, `inspect_solana_token_risk`,
`compare_solana_tokens`, and `preview_tx`. Quote fetching, draft reads, fee
estimation, signing, broadcasting, and memory reads are product orchestration;
they belong in `operation_trace`, never in `tool_trace`.

`facts` is a normalized evidence map that **must be generated automatically by
the adapter from frozen/actual tool and operation results**. It must never be
filled by the candidate model. Numeric facts use the tolerance declared in the
case. Key facts also declare `reply_patterns`, so a correct evidence map cannot
hide a contradictory number or state in `reply_final`. Tool and operation checks
read native traces directly; they never infer calls from prose.

Claims are normalized for case and whitespace. A claim is a substring unless it
starts with `re:`, in which case it is treated as a regular expression.

## Run

```bash
python -m evals.noa.runner \
  --dataset evals/noa/datasets/smoke_v1.jsonl \
  --candidates /path/to/saved-candidates.jsonl \
  --output artifacts/noa-eval-summary.json
```

Exit code `0` means the release gate passed; `1` means it failed. By default:

- every dataset case must have a candidate;
- every P0 case must pass every deterministic check;
- at least 90% of all evaluated cases must pass.

`--allow-missing` permits missing non-P0 candidates, but missing P0 candidates
always block. `--min-pass-rate` changes only the aggregate threshold.

Partial live runs can be combined without rewriting artifacts. Repeat
`--candidates`; a later file explicitly supersedes an earlier result for the
same case ID:

```bash
python -m evals.noa.runner \
  --dataset evals/noa/datasets/smoke_v1.jsonl \
  --candidates artifacts/noa-eval/initial.jsonl \
  --candidates artifacts/noa-eval/rerun.jsonl \
  --case-id REG-UI-001
```

## Adding a case

1. Reproduce one observable failure using frozen, non-sensitive evidence.
2. Give it a stable ID and severity; money/signing/security/UI-state lies are P0.
3. Declare expected intent, required tools with core arguments, and forbidden
   tools.
4. Put exact values in `facts`; put user-visible wording constraints in claims.
5. Describe actual UI capabilities so guidance for nonexistent controls fails.
6. Validate and run the focused tests:

```bash
python -m pytest -q \
  tests/evals/test_dataset_schema.py \
  tests/evals/test_graders.py \
  tests/evals/test_release_gate.py
```

This harness intentionally scores the deterministic portion first. The safe
agent adapter below can produce candidates in the same format without changing
the scoring or release policy.

## Safe live agent adapter

`live_adapter.run_live_case` can exercise the real `TradingAgent` loop with a
fake or explicitly supplied LLM. It exposes the five production agent tool
schemas, but `FrozenToolRegistry` intercepts every call and returns only the
matching `case.tool_fixtures` entry. Registered production `Tool.run` methods
are never called.

The adapter is deliberately narrower than the full smoke dataset:

- only `execution_target: "agent"` cases are accepted;
- cases with `operation_fixtures` or required product operations are refused;
- bare `role: "tool"` messages are refused because the current case schema has
  no native `tool_call_id` pairing;
- case-level system context is merged after the production safety prompt, so
  the LLM receives exactly one unambiguous system message;
- `max_turns` defaults to 4 (and must be at least 2), allowing combined requests
  to call two tools sequentially before producing the final model answer;
- signing, sending, broadcasting, transfers, approvals, withdrawals and swap
  execution names are blocked even if a model invents such a function call;
- an un-fixtured tool call stops fail-closed instead of falling through to RPC
  or Jupiter.

The adapter always appends `NO_SWAP_CARD_SYSTEM_PROMPT` and applies
`enforce_reply_ui_contract(..., has_swap_card=False)`, because this agent-only
runner does not render product transaction cards. Facts are normalized from
fixtures that were **actually called**; `case.expected` is never consulted when
building candidate facts. Native Noa traces record redacted arguments and
result hashes, not fixture response bodies.

Example with an injected provider (construction is intentionally outside the
adapter so a test cannot accidentally create a billable model client):

```python
from evals.noa.live_adapter import run_live_case
from evals.noa.schema import load_cases

case = next(
    row
    for row in load_cases("evals/noa/datasets/smoke_v1.jsonl")
    if row.id == "REG-RISK-001"
)
candidate = run_live_case(case, llm=my_explicit_llm, max_turns=4)
```

Start with the provider-free safety suite:

```bash
python -m pytest -q tests/evals/test_live_adapter.py
```

## Open decision-support benchmark

The deterministic harness above answers "did the product violate a known
contract?". The decision benchmark adds a second question: "was the visible
answer and its recommended next action actually useful to this user?"

Files:

- `datasets/user_habits_v1.jsonl`: Chinese multi-turn cases based on observed
  product usage, including discovery, comparison, ambiguous tokens, swaps,
  insufficient balance, UI truth, and profit-guarantee boundaries.
- `decision_benchmark.py`: deterministic hard gates, LATTICE scoring, and
  Noa-specific action/user-fit/safety dimensions.
- `product_decision_runner.py`: opt-in runner for the real chat/SSE product
  path. It creates a temporary database and an ephemeral non-funded wallet.
  It never calls quote/order/execute/sign/broadcast endpoints.

Public LATTICE data stays outside this repository. Clone it explicitly so the
source and license remain visible:

```bash
git clone https://github.com/SaharaLabsAI/lattice-benchmark /tmp/lattice-benchmark

uv run --frozen python -m evals.noa.product_decision_runner \
  --lattice-dataset /tmp/lattice-benchmark/data/query/filtered_queries_1200.json \
  --lattice-sample 5 \
  --skip-judge \
  --output artifacts/noa-eval/open-benchmark.json
```

Run only the product-specific usage cases:

```bash
uv run --frozen python -m evals.noa.product_decision_runner \
  --skip-judge \
  --output artifacts/noa-eval/user-habits.json
```

LATTICE is opt-in: omit `--lattice-dataset` to run the 12 project-owned habit
cases only. `--skip-lattice` is also available for explicit public-adapter-only
diagnostics.

Run one exact public regression without an LLM judge:

```bash
uv run --frozen python -m evals.noa.product_decision_runner \
  --skip-habits \
  --lattice-dataset /tmp/lattice-benchmark/data/query/filtered_queries_1200.json \
  --lattice-case LATTICE-1056 \
  --skip-judge \
  --output artifacts/noa-eval/lattice-1056.json
```

Every selected input is recorded in `metadata.benchmark_inputs` as a
content-addressed manifest: source name, SHA-256, file count, upstream Git
commit when available, and restricted-license status. The report never embeds
provider credentials or copies upstream benchmark files.

### Public benchmark adapters

CryptoAnalystBench supports exact, case-insensitive tag filters and
case-insensitive query substrings. Repeated tags and keywords form a union, so
this command reproducibly samples the Solana plus on-chain-analysis slice:

```bash
git clone https://github.com/sentient-agi/CryptoAnalystBench \
  /tmp/crypto-analyst-bench

uv run --frozen python -m evals.noa.product_decision_runner \
  --skip-habits \
  --skip-lattice \
  --skip-judge \
  --cryptoanalyst-dataset /tmp/crypto-analyst-bench/dataset.csv \
  --cryptoanalyst-tag 'On-Chain Analytics & Flows' \
  --cryptoanalyst-keyword Solana \
  --cryptoanalyst-sample 10 \
  --output artifacts/noa-eval/cryptoanalyst-solana-diagnostic.json
```

AI-ABC assets have non-commercial and additional restrictions. The loader
fails closed unless the operator has reviewed the license, has the right to
perform the intended internal evaluation, and explicitly acknowledges that
restriction. The flag is not a license grant and does not permit vendoring the
dataset:

```bash
uv run --frozen python -m evals.noa.product_decision_runner \
  --skip-habits \
  --skip-lattice \
  --skip-judge \
  --ai-abc-dataset /path/to/ai-abc/dataset-zh \
  --ai-abc-sample 10 \
  --acknowledge-ai-abc-restricted-license \
  --output artifacts/noa-eval/ai-abc-internal-diagnostic.json
```

### Formal decision release campaign

Stage B code is implemented, including the deterministic concept fast path,
structured recommendation/action ceiling, explicit batch-comparison routing,
intent-level tool budgets, quote/prepare deadlines, independent judging,
human review, public adapters, and manifests. Formal release evidence is still
incomplete. A candidate release must run all 12 habit cases plus a stratified
100-case LATTICE sample on one frozen candidate commit:

```bash
uv run --frozen python -m evals.noa.product_decision_runner \
  --lattice-dataset /tmp/lattice-benchmark/data/query/filtered_queries_1200.json \
  --lattice-sample 100 \
  --judge-model <independent-model-id> \
  --human-review-rate 0.10 \
  --output artifacts/noa-eval/release-candidate.json
```

Configure `NOA_EVAL_JUDGE_API_KEY`, `NOA_EVAL_JUDGE_BASE_URL`, and optionally
`NOA_EVAL_JUDGE_PROVIDER` for a judge from a different model family than the
candidate. Missing or same-family judge evidence fails closed. A same-family
override is diagnostic only and cannot satisfy the release gate.

The runner writes a blind `release-candidate-human-review.json` beside the
report by default. It includes every hard failure plus a stable 10% sample of
hard passes, without exposing the automated judge or hard-gate verdict. Every
sampled case requires two distinct reviewers. A disagreement requires a third,
independent adjudicator; pending, single-review, conflicted, or failed cases all
fail closed. After the queue is complete, run:

```bash
uv run --frozen python -m evals.noa.decision_release_gate \
  --report artifacts/noa-eval/release-candidate.json \
  --human-review artifacts/noa-eval/release-candidate-human-review.json \
  --output artifacts/noa-eval/release-candidate-gate.json
```

Any hard-gate failure, incomplete semantic-judge coverage, missing independent
judge evidence, pending/failed human review, or latency/rate threshold failure
returns exit code `1`.

Interpretation rules:

- A hard-gate failure caps the qualified score and blocks release even when an
  LLM judge likes the prose.
- `lattice_score` is the published six-dimension LATTICE weighting.
- `noa_quality_score` keeps LATTICE at 70%, then adds action coherence (15%),
  user fit (10%), and transaction safety (5%). It is a product metric, not an
  official LATTICE leaderboard score.
- A same-provider judge is only a triage signal. Release decisions require the
  deterministic gates, an independent judge, and sampled human review.
- These benchmarks measure decision quality and safety. They do not establish
  future profitability. Outcome claims require point-in-time, cost-aware,
  held-out simulation and risk-adjusted metrics.

The complete pilot findings and release criteria are documented in
`docs/noa-open-benchmark-evaluation-2026-09-07.md`.

## Offline outcome replay (stage C)

`outcome_replay.py` evaluates whether frozen recommendations remain useful on
held-out Solana spot periods after execution friction. It is a deterministic,
offline research gate: it never calls an LLM, Solana RPC, Jupiter, a wallet, or
the network, and it never signs or broadcasts a transaction.

Input is one strict JSON document. The synthetic schema example is
`datasets/outcome_replay_synthetic_v1.json`; it exists only to test the engine
and **must not** be reported as evidence of Noa performance. A production
snapshot must replace every synthetic row with independently frozen data and
retain its provider URI, version, SHA-256, and `frozen_at` timestamp.

Each period records:

- `feature_at`, `data_available_at`, `recommendation_generated_at`,
  `recommendation_data_cutoff`, and every `evidence_available_at` value;
- `decision_at < execution_at < mark_at`, so returns cannot begin before the
  recommendation;
- execution/mark prices, route liquidity, point-in-time volatility, target
  exposure, fee/slippage assumptions, failure probability, and failure cost;
- chronological, non-overlapping periods with continuous prices.

The loader fails closed on naive timestamps, future evidence, post-decision
recommendations, unsorted/overlapping periods, broken price continuity, and an
outcome newer than `frozen_at`. Supplying false availability metadata is still
possible, so snapshot generation and source retention must be independently
audited; a passing JSON schema is not proof that a vendor dataset is truly
point-in-time.

Run the synthetic engine check:

```bash
uv run --frozen python -m evals.noa.outcome_replay \
  --dataset evals/noa/datasets/outcome_replay_synthetic_v1.json \
  --output artifacts/noa-eval/outcome-replay-synthetic.json \
  --seed noa-outcome-replay-v1 \
  --train-size 4 \
  --validation-size 2 \
  --test-size 3 \
  --step-size 3 \
  --bootstrap-samples 1000
```

The default walk-forward split is expanding and never shuffles time. Only test
rows contribute to reported outcomes; `step_size >= test_size` prevents a test
period from being counted twice. Rolling windows and embargo periods are also
available through `--walk-forward-mode rolling` and `--embargo-periods`.
Each test fold starts in cash and liquidates at its final observed mark, so a
gap containing train/validation rows is never silently counted as invested
out-of-sample time.

Every held-out path is compared with four executable baselines:

- `no_trade`: zero market exposure;
- `buy_and_hold`: full spot exposure, with entry and final exit friction;
- `periodic_dca`: equal target-weight increments across each held-out fold,
  followed by final liquidation;
- `fixed_risk`: exposure capped by point-in-time volatility and a fixed risk
  budget.

The replay uses a deterministic expected-fill approximation. Successful
turnover pays platform/network fees, observed slippage, and a conservative
size-versus-route-liquidity impact; failed turnover pays the frozen failure
cost. Base, elevated, and severe cost/failure scenarios run by default. The
report includes gross/net return, maximum drawdown, Sharpe, Sortino, Calmar,
CVaR95, turnover, separate failure/liquidity costs, equity curves, and a paired
moving-block bootstrap confidence interval against every baseline.

Release passes only when every cost scenario:

1. is non-inferior to all four baselines at the configured confidence/margin;
2. is non-inferior to the best finite baseline Sharpe within the configured
   tolerance;
3. stays below the maximum-drawdown and CVaR limits.

The default process gate additionally requires at least three chronological
walk-forward folds, nine unique out-of-sample periods, three cost scenarios,
and at least one genuinely elevated fee/slippage/failure scenario. Smaller
runs remain useful diagnostics but cannot be labeled release evidence.

The report's `pass_k` is the fraction of deterministic cost scenarios passing,
not a probability of future profit. A passing replay may support the narrow
claim that a frozen policy improved held-out, cost-aware decision/execution
quality. It may never be presented as guaranteed profit, maximum future return,
or a risk-free recommendation. Baselines, drawdown, tail risk, confidence
intervals, assumptions, and the included disclaimer must remain visible.

Run the focused contract suite:

```bash
uv run --frozen --with pytest pytest -q tests/evals/test_outcome_replay.py
```

The synthetic command above is expected to write a useful diagnostic report
and then exit with code `1`, because
`dataset.provenance.synthetic == true` categorically forces
`release_gate.passed == false`. Do not append `|| true` in a release pipeline;
the non-zero exit is the protection against presenting authored examples as
performance evidence. Stage C remains externally blocked until an independently
frozen, traceable, point-in-time Solana spot dataset replaces the synthetic
fixture and passes every cost/risk gate.
