"""Solana 集群（mainnet / devnet）与 RPC 配置。"""

from __future__ import annotations

import os


def get_cluster() -> str:
    raw = (os.getenv("SOLANA_CLUSTER") or "mainnet-beta").strip().lower()
    if raw in ("devnet", "testnet", "test"):
        return "devnet"
    return "mainnet-beta"


def is_devnet() -> bool:
    return get_cluster() == "devnet"


def get_rpc_url() -> str:
    explicit = (os.getenv("SOLANA_RPC_URL") or "").strip()
    if explicit:
        return explicit
    if is_devnet():
        return "https://api.devnet.solana.com"
    return "https://api.mainnet-beta.solana.com"
