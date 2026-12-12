"""POST /wallet/link user_id 推导（addr_evm_ / addr_sol_）"""

import pytest

from hello_agents.api.services.wallet import _derive_user_id_from_connections
from hello_agents.wallet import ChainId, Connection


def test_derive_evm_lowercase():
    uid = _derive_user_id_from_connections(
        [Connection(chain_id=ChainId.ETHEREUM, address="0xAbCdef0000000000000000000000000000AbCd")]
    )
    assert uid == "addr_evm_0xabcdef0000000000000000000000000000abcd"


def test_derive_solana_preserves_case():
    pk = "So11111111111111111111111111111111111111112"
    uid = _derive_user_id_from_connections([Connection(chain_id=ChainId.SOLANA, address=pk)])
    assert uid == f"addr_sol_{pk}"


def test_derive_evm_bsc():
    uid = _derive_user_id_from_connections(
        [Connection(chain_id=ChainId.BSC, address="0x0000000000000000000000000000000000000001")]
    )
    assert uid == "addr_evm_0x0000000000000000000000000000000000000001"


def test_empty_connections_raises():
    with pytest.raises(ValueError, match="connections must not be empty"):
        _derive_user_id_from_connections([])
