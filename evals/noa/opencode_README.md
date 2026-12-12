# Experimental OpenCode comparison adapter

`opencode_adapter.run_opencode_case(...)` returns the existing `CandidateOutput`
only after a real, explicitly enabled engine run. It is not connected to the
production agent factory. A missing executable, wrong version, unsafe case,
missing fixture, transport error, budget overrun or timeout raises an error;
none produces a fabricated candidate.

## Contract and invocation

The adapter supports **OpenCode 1.18.32 only**, using the documented v1
`run --format json --agent ... --model ...` interface and local stdio MCP.
Supply a separately installed trusted executable and explicit model settings:

```python
from evals.noa.opencode_adapter import run_opencode_case

candidate = run_opencode_case(
    case,
    enabled=True,
    executable="/absolute/path/to/opencode",
    expected_version="1.18.32",
    model="your-model-id",
    base_url="https://your-provider.example/compatible-mode/v1",
    api_key=model_key,  # parent-process credential; never in child env/config
    max_turns=4,
    timeout_seconds=120,
)
```

No installation or credential discovery is performed. The caller should use
synthetic conversations and frozen fixtures, not real wallet data. Production
operation cases and signing/broadcast tools are refused. Existing scoring and
comparison tools consume the resulting candidate unchanged.

## Safety boundary

- Fresh temporary HOME, XDG state and working directory; no inherited env,
  `.env`, user auth, project config, skills or plugins. Managed OpenCode config
  causes refusal because it can override the intended restrictions.
- Default-deny engine tool permissions; only exact fixture MCP tools are
  allowed. The parent model proxy independently rejects any non-fixture tools
  advertised to the model and any model ID other than the configured one.
- The model credential stays in the parent. The child receives separate,
  short-lived local broker tokens. The proxy forwards only to the explicit
  chat-completions endpoint, without ambient proxy env or redirect following.
- The MCP child is a copied dependency-free bridge, not a production tool
  server. The parent `FrozenToolRegistry` records real fixture calls and derives
  facts from those calls. Model-authored JSON is never execution evidence.
- A bounded wall clock, output size and provider-request cap apply; cleanup
  terminates the newly created process group, including MCP descendants.

**This is not an OS sandbox.** The trusted OpenCode executable still runs as the
host user and can access host resources at the OS level. Use a disposable
container/VM for hostile prompts or stronger filesystem/network isolation.
The adapter does not claim to prevent a compromised engine binary from acting.

## Interpreting comparison results

`structured_ui.engine_evaluation` records verified engine version, requested
model, observed provider model IDs/sampling, actual request count, wall time,
native token metadata (when present), prompt hash and endpoint hash. Cost stays
`null` because no provider price is assumed. An empty token field is unknown,
not zero.

CLI history is serialized into a single user input, unlike native-role history.
OpenCode adds its own harness instructions. The request cap includes auxiliary
model work, so it is not equivalent to the native agent's loop counter. These
are comparison confounds, not reasons to declare a winner. Offline tests use a
clearly labeled fake CLI/local provider to verify transport; they do not measure
OpenCode answer quality.

## Verified primary interfaces

- [v1 CLI run](https://opencode.ai/docs/cli/#run)
- [v1 MCP](https://opencode.ai/docs/mcp-servers/#local)
- [v1 permissions](https://opencode.ai/docs/permissions/)
- [Pinned CLI JSON event implementation](https://github.com/anomalyco/opencode/blob/v1.18.32/packages/opencode/src/cli/cmd/run.ts)
- [Pinned config precedence](https://github.com/anomalyco/opencode/blob/v1.18.32/packages/opencode/src/config/config.ts)
- [Security model: no sandbox](https://github.com/anomalyco/opencode/blob/v1.18.32/SECURITY.md)

V2 documentation describes different SDK, config and server contracts. Do not
replace the pinned binary with V2 or an arbitrary v1 patch without revisiting
the adapter and its security/transport tests.
