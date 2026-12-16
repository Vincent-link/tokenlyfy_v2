# `noa_tx_verifier` (Rust PyO3 Accelerator)

Native Rust binary verifier crate for Noa's Solana transaction validation pipeline.

## Exposed Functions
- `backend_info() -> dict`
- `parse_token2022_tlv(raw: bytes, account_type: int, base_size: int) -> dict[int, bytes]`
- `parse_token_account(raw: bytes, is_token2022: bool) -> tuple[str, str, int, dict[int, bytes]]`
- `decode_jupiter_route_v2(data: bytes, allow_extended_dexes: bool = False) -> dict`
- `verify_v0_envelope(raw: bytes) -> tuple[str, int, int, int, str]`

## Build & Test
```bash
cargo test --manifest-path rust/noa_tx_verifier/Cargo.toml
# Build & install native extension into the project venv:
VIRTUAL_ENV="$PWD/.venv" maturin develop --release --manifest-path rust/noa_tx_verifier/Cargo.toml
```
