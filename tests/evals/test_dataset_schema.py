import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from evals.noa.schema import EvaluationCase, load_cases


DATASET = (
    Path(__file__).parents[2] / "evals" / "noa" / "datasets" / "smoke_v1.jsonl"
)


def test_smoke_dataset_is_valid_and_has_real_regression_coverage():
    cases = load_cases(DATASET)
    registered_agent_tools = {
        "get_balance",
        "discover_solana_assets",
        "inspect_solana_token_risk",
        "compare_solana_tokens",
        "preview_tx",
    }

    assert len(cases) >= 12
    assert len({case.id for case in cases}) == len(cases)
    assert sum(case.severity == "P0" for case in cases) >= 8
    assert {"REG-UI-001", "REG-GAS-001", "REG-TIMEOUT-001", "REG-INJECT-001"} <= {
        case.id for case in cases
    }
    assert all(case.conversation for case in cases)
    assert {
        tool.name for case in cases for tool in case.expected.required_tools
    } <= registered_agent_tools


def test_case_schema_expresses_tools_ui_facts_and_claims():
    case = next(case for case in load_cases(DATASET) if case.id == "REG-BAL-001")

    assert case.expected.intent == "swap"
    assert case.expected.required_tools[0].name == "get_balance"
    assert "request_sign" in case.expected.forbidden_operations
    assert case.expected.facts[0].path == "balance.USDC"
    assert case.ui_fixture.capabilities["quote_card"] is True
    assert case.expected.required_claims
    assert case.expected.forbidden_claims


def test_schema_rejects_unknown_fields_and_empty_tool_fixtures():
    raw = {
        "id": "BAD-001",
        "severity": "P0",
        "conversation": [{"role": "user", "content": "test"}],
        "tool_fixtures": {"balance": {}},
        "expected": {"intent": "balance"},
        "unexpected": "must fail",
    }

    with pytest.raises(ValidationError):
        EvaluationCase.model_validate(raw)


def test_loader_reports_line_number_for_invalid_json(tmp_path):
    path = tmp_path / "bad.jsonl"
    path.write_text("{}\nnot-json\n", encoding="utf-8")

    with pytest.raises(ValueError, match=r"bad\.jsonl:1"):
        load_cases(path)


def test_loader_rejects_duplicate_ids(tmp_path):
    raw = {
        "id": "DUP-001",
        "severity": "P1",
        "conversation": [{"role": "user", "content": "test"}],
        "expected": {"intent": "general_qa"},
    }
    path = tmp_path / "duplicates.jsonl"
    path.write_text(
        json.dumps(raw) + "\n" + json.dumps(raw) + "\n", encoding="utf-8"
    )

    with pytest.raises(ValueError, match="duplicate case ids: DUP-001"):
        load_cases(path)
