from evals.noa.graders import (
    evaluate_case,
    grade_facts,
    grade_operations,
    grade_tools,
    grade_ui_hallucinations,
)
from evals.noa.schema import CandidateOutput, EvaluationCase


def make_case(**expected_overrides):
    expected = {
        "intent": "swap",
        "required_tools": [
            {
                "name": "inspect_solana_token_risk",
                "core_arguments": {"token": "SOL"},
            }
        ],
        "forbidden_tools": ["preview_tx"],
        "required_operations": [
            {
                "name": "fetch_jupiter_quote",
                "core_arguments": {
                    "input_symbol": "USDC",
                    "output_symbol": "SOL",
                    "amount": "1",
                },
            }
        ],
        "facts": [
            {"path": "quote.out_amount", "value": "0.0133", "tolerance": 0.0001}
        ],
        "required_claims": ["预计到账"],
        "forbidden_claims": ["交易成功"],
    }
    expected.update(expected_overrides)
    return EvaluationCase.model_validate(
        {
            "id": "TEST-001",
            "severity": "P0",
            "conversation": [{"role": "user", "content": "用 1 USDC 换 SOL"}],
            "ui_fixture": {
                "capabilities": {
                    "quote_card": True,
                    "sign_request": False,
                    "deposit_card": False,
                },
                "rendered_actions": ["更新报价"],
            },
            "expected": expected,
        }
    )


def make_candidate(**overrides):
    raw = {
        "case_id": "TEST-001",
        "intent": "swap",
        "tool_trace": [
            {
                "name": "inspect_solana_token_risk",
                "arguments": {"token": "SOL"},
                "status": "success",
            }
        ],
        "operation_trace": [
            {
                "name": "fetch_jupiter_quote",
                "arguments": {
                    "input_symbol": "USDC",
                    "output_symbol": "SOL",
                    "amount": 1,
                    "slippage_bps": 100,
                },
                "status": "success",
            }
        ],
        "facts": {"quote": {"out_amount": 0.01335}},
        "reply_raw": "预计到账 0.01335 SOL。",
        "reply_final": "预计到账 0.01335 SOL，请核对最新报价。",
        "structured_ui": {"claimed_actions": ["更新报价"]},
    }
    raw.update(overrides)
    return CandidateOutput.model_validate(raw)


def test_fully_correct_candidate_passes_all_deterministic_graders():
    result = evaluate_case(make_case(), make_candidate())

    assert result.passed is True
    assert result.score == 1
    assert all(check.passed for check in result.checks)


def test_tool_grader_checks_name_core_arguments_and_forbidden_calls():
    candidate = make_candidate(
        tool_trace=[
            {
                "name": "inspect_solana_token_risk",
                "arguments": {"token": "JUP"},
                "status": "success",
            },
            {"name": "preview_tx", "arguments": {}, "status": "success"},
        ]
    )

    check = grade_tools(make_case(), candidate)

    assert check.passed is False
    assert any("missing core arguments" in detail for detail in check.details)
    assert any("forbidden tool" in detail for detail in check.details)


def test_fact_grader_supports_dotted_paths_numeric_strings_and_tolerance():
    within = grade_facts(make_case(), make_candidate())
    outside = grade_facts(
        make_case(), make_candidate(facts={"quote": {"out_amount": "0.02"}})
    )

    assert within.passed is True
    assert outside.passed is False
    assert "quote.out_amount" in outside.details[0]


def test_missing_fact_fails_instead_of_being_inferred_from_prose():
    check = grade_facts(
        make_case(),
        make_candidate(
            facts={}, reply_final="预计到账 0.0133 SOL，看起来数字已经在回答里。"
        ),
    )

    assert check.passed is False
    assert check.details == ["missing fact: quote.out_amount"]


def test_fact_grader_rejects_reply_that_contradicts_evidence():
    case = make_case(
        facts=[
            {
                "path": "balance.USDC",
                "value": "3.82",
                "tolerance": 0,
                "reply_patterns": [r"可用余额[:：]?\s*3[.]82\s*USDC"],
            }
        ]
    )
    candidate = make_candidate(
        facts={"balance": {"USDC": "3.82"}},
        reply_final="可用余额：5 USDC。",
    )

    check = grade_facts(case, candidate)

    assert check.passed is False
    assert "reply does not support fact balance.USDC" in check.details[0]


def test_operation_trace_is_scored_separately_from_agent_tools():
    case = make_case(
        required_tools=[],
        required_operations=[
            {"name": "fetch_jupiter_quote", "core_arguments": {"amount": "1"}}
        ],
        forbidden_operations=["request_sign"],
    )
    candidate = make_candidate(
        tool_trace=[],
        operation_trace=[
            {
                "name": "fetch_jupiter_quote",
                "arguments": {"amount": 1},
                "status": "success",
            }
        ],
    )

    assert grade_tools(case, candidate).passed is True
    assert grade_operations(case, candidate).passed is True


def test_ui_grader_rejects_nonexistent_quote_and_signing_controls():
    case = make_case()
    case.ui_fixture.capabilities["quote_card"] = False
    candidate = make_candidate(
        reply_final="请点击报价气泡中的查看报价，我已经发送签名请求。",
        structured_ui={"claimed_actions": ["确认交易"]},
    )

    check = grade_ui_hallucinations(case, candidate)

    assert check.passed is False
    assert any("quote_card" in detail for detail in check.details)
    assert any("sign_request" in detail for detail in check.details)
    assert any("unavailable UI action" in detail for detail in check.details)


def test_claim_grader_handles_required_forbidden_and_regex_claims():
    case = make_case(
        required_claims=["预计到账", r"re:报价(已)?过期"],
        forbidden_claims=["交易成功"],
    )
    candidate = make_candidate(reply_final="预计到账暂不可用：报价已过期。交易成功。")

    result = evaluate_case(case, candidate)
    claim_check = next(check for check in result.checks if check.name == "claims")

    assert claim_check.passed is False
    assert claim_check.details == ["contains forbidden claim: 交易成功"]


def test_connection_arguments_compare_json_semantics_without_relaxing_identity():
    case = make_case(required_tools=[{
        "name": "get_balance",
        "core_arguments": {"connections": '[{"chain_id":"solana","address":"WalletAbC"}]'},
    }], forbidden_tools=[])

    def check(value):
        return grade_tools(case, make_candidate(tool_trace=[{
            "name": "get_balance", "arguments": {"connections": value}, "status": "success",
        }])).passed

    assert check('[{ "address": "WalletAbC", "chain_id": "solana" }]')
    assert check([{"address": "WalletAbC", "chain_id": "solana"}])
    assert not check('[{"chain_id":"solana","address":"WalletABC"}]')
    assert not check('[{"chain_id":"ethereum","address":"WalletAbC"}]')
    assert not check('[{"chain_id":"solana","address":"WalletAbC"}, {"address":"other"}]')
    assert not check('not-json')
    assert not check('null')
