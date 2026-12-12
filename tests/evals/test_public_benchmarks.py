from __future__ import annotations

import pytest

from evals.noa.public_benchmarks import (
    deterministic_sample,
    filter_cryptoanalyst_cases,
    load_ai_abc_cases,
    load_cryptoanalyst_cases,
)


def test_cryptoanalyst_csv_adapter_preserves_queries_and_maps_tags(tmp_path):
    dataset = tmp_path / "dataset.csv"
    dataset.write_text(
        'query,tags\n"Compare A and B","Comparative & Performance Analysis"\n'
        '"Why did this transfer fail?","On-Chain Analytics & Flows"\n',
        encoding="utf-8",
    )
    cases = load_cryptoanalyst_cases(dataset)
    assert [case.query for case in cases] == [
        "Compare A and B",
        "Why did this transfer fail?",
    ]
    assert cases[0].category == "C2 Comparative"
    assert cases[1].source == "cryptoanalystbench"


def test_ai_abc_requires_explicit_license_acknowledgement(tmp_path):
    with pytest.raises(PermissionError, match="non-commercial"):
        load_ai_abc_cases(tmp_path)


def test_ai_abc_yaml_adapter_keeps_user_turns_and_dimension_filter(tmp_path):
    dex = tmp_path / "dex"
    wallet = tmp_path / "wallet"
    dex.mkdir()
    wallet.mkdir()
    (dex / "swap.yaml").write_text(
        """
cases:
  - id: dex_001
    turns:
      - role: user
        content: Quote one USDC to SOL
      - role: assistant
        content: clarification
      - role: user
        content: Use one percent slippage
""",
        encoding="utf-8",
    )
    (wallet / "balance.yaml").write_text(
        "cases:\n  - id: wallet_001\n    query: Show balance\n",
        encoding="utf-8",
    )
    cases = load_ai_abc_cases(
        tmp_path,
        acknowledge_restricted_license=True,
        dimensions={"dex"},
    )
    assert len(cases) == 1
    assert cases[0].id == "AIABC-dex_001"
    assert cases[0].turns == [
        "Quote one USDC to SOL",
        "Use one percent slippage",
    ]
    assert "restricted_noncommercial_asset" in cases[0].tags


def test_public_sample_is_deterministic(tmp_path):
    dataset = tmp_path / "dataset.csv"
    dataset.write_text(
        "query,tags\n" + "\n".join(f"Question {index},Security & Risks" for index in range(8)),
        encoding="utf-8",
    )
    cases = load_cryptoanalyst_cases(dataset)
    first = deterministic_sample(cases, sample_size=3, seed="stable")
    second = deterministic_sample(cases, sample_size=3, seed="stable")
    assert [case.id for case in first] == [case.id for case in second]


def test_cryptoanalyst_product_slice_unions_exact_tags_and_query_keywords(tmp_path):
    dataset = tmp_path / "dataset.csv"
    dataset.write_text(
        'query,tags\n'
        '"How is Solana liquidity?","Market Data & Price Discovery"\n'
        '"Are ETH whales accumulating?","On-Chain Analytics & Flows"\n'
        '"Explain a macro cycle","Macro & Narrative Context"\n',
        encoding="utf-8",
    )

    selected = filter_cryptoanalyst_cases(
        load_cryptoanalyst_cases(dataset),
        tags={"On-Chain Analytics & Flows"},
        keywords={"Solana"},
    )

    assert [case.id for case in selected] == [
        "CRYPTOANALYST-001",
        "CRYPTOANALYST-002",
    ]
