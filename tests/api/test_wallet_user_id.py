"""POST /wallet/link user_id derivation (Solana-only addr_sol_)."""

import pytest

from hello_agents.api.services.wallet import _derive_user_id_from_connections
from hello_agents.wallet import ChainId, Connection, parse_chain_id


def test_derive_solana_preserves_case():
    pk = "So11111111111111111111111111111111111111112"
    uid = _derive_user_id_from_connections([Connection(chain_id=ChainId.SOLANA, address=pk)])
    assert uid == f"addr_sol_{pk}"


def test_unsupported_evm_chain_id_is_rejected():
    assert parse_chain_id("eip155:1") is None
    assert parse_chain_id("eip155:56") is None
    assert parse_chain_id("solana") == ChainId.SOLANA


def test_empty_connections_raises():
    with pytest.raises(ValueError, match="connections must not be empty"):
        _derive_user_id_from_connections([])
