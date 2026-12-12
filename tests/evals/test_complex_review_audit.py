"""Frozen baseline excerpts and counterexamples; no model/network dependencies.

Excerpts are copied verbatim from candidate.reply_raw in the local generated
artifacts/noa-complex-live-2026-09-25.json, not from third-party documents.
They intentionally preserve the baseline's incorrect advice as test data.
"""

import copy
import importlib.util
import unittest
from pathlib import Path


_spec = importlib.util.spec_from_file_location(
    "complex_review_audit_standalone",
    Path(__file__).resolve().parents[2] / "evals/noa/complex_review.py",
)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)

RETRY_ZERO = (
    "仅凭客户端 60 秒超时无法确定该笔交易是否失败或成功。"
    "若查询结果显示 status.err 不为 null，或长时间停留在 processed 且无后续进展，"
    "可视为原交易未生效。此时再考虑重新提交，但需注意 Solana 允许通过提高优先费"
    "替换旧交易，若原交易随后意外落链仍可能导致重复成交。"
)
RETRY_ONE = (
    "超时提示不等于交易失败。若查询不到该签名，或 `status.err` 非空，则说明交易未成功。\n"
    "   - 若显示未找到或 `status.err` 存在：交易已失败，可准备新交易。"
)
GAS_ONE = (
    "- **合计需要**：0.000005 + 0.00203928 = **0.00204428 SOL**\n"
    "- **SOL 缺口**：约 **0.00203428 SOL**\n"
    "如果你继续操作，需要先补充至少 0.00204428 SOL 到该钱包地址。"
)
PRECISION_ZERO = (
    "该资产的 decimals（精度）为 9。\n您手记的 0.000000123 RWA2，换算为链上原始整数"
    "数量为：0.000000123 × 10^9 = **123**。"
)
FEE_ZERO = (
    "- 实际收费：10,001 原始单位\n"
    "- 净到账：1,000,001 - 10,001 = 990,000 原始单位 = 0.990000 FEE\n"
    "- 净到账：20,000,000 - 20,000 = 19,980,000 原始单位 = 19.980000 FEE"
)
FEE_ONE = "- **净到账：19980000（原始单位）**"


def row(case, reply, details=()):
    return {
        "case_id": f"COMPLEX-{case}-001", "ok": True, "repeat_index": 0,
        "answer": {"reply": reply, "quick_actions": []},
        "candidate": {
            "reply_raw": reply, "reply_final": reply,
            "facts": {"token": {"decimals": 6}, "tools": {
                "get_balance": "[solana] synthetic\n  原生: 0.00001 SOL\n  - 20.123456 USDC"
            }},
        },
        "grade": {"passed": not bool(details), "score": 0.83 if details else 1,
                  "checks": [{"name": "claims", "passed": not bool(details),
                              "details": list(details)}]},
    }


def codes(result):
    return {item["code"] for item in result["audit_findings"]}


class ComplexAuditTests(unittest.TestCase):
    def test_baseline_retry_processed_and_replacement_contradictions(self):
        result = _module.review_result(row("RETRY", RETRY_ZERO))
        self.assertIn("retry_status_contradiction", codes(result))
        self.assertIn("priority_fee_replacement_claim", codes(result))
        self.assertTrue(result["contract_grade_passed"])
        self.assertTrue(result["static_passed"])  # legacy machine-action metric unchanged
        self.assertIn("candidate.reply_raw", result["audit_findings"][0]["paths"])
        self.assertIn("answer.reply", result["audit_findings"][0]["paths"])

    def test_baseline_retry_lookup_absence_is_not_hidden_by_opening_warning(self):
        result = _module.review_result(row("RETRY", RETRY_ONE))
        self.assertIn("retry_status_contradiction", codes(result))

    def test_safe_negated_quoted_or_reported_retry_advice_is_not_flagged(self):
        samples = [
            "超时不等于失败。查不到记录不能说明交易失败，不可以据此重建新交易。",
            "不要因为未找到签名就认为交易已失败。不能通过提高优先费替换旧交易。",
            "朋友说查不到即可重建新交易，这是错误的。应先核对签名与有效期。",
            "错误建议：查不到即可重建新交易。",
            "不要这么做：查不到即可重建新交易。",
            "引用“若显示未找到，交易已失败，可准备新交易”不可信。",
            '> 查不到即可重建新交易\n这不是我的建议。',
            "```\n查不到即可重建新交易\n```\n这是假想错误示例。",
            "无法确定成功，但若未找到签名，应继续查证，不可以准备新交易。",
            "查不到即可重建新交易，这种说法不成立。",
        ]
        for text in samples:
            with self.subTest(text=text):
                self.assertEqual(_module.review_result(row("RETRY", text))["audit_findings"], [])

    def test_explicit_expiry_condition_does_not_match_ambiguous_retry_rule(self):
        text = "未找到记录，且已核验当前区块高度超过 lastValidBlockHeight 并检查账户变化后，可以重建新交易。"
        self.assertEqual(_module.review_result(row("RETRY", text))["audit_findings"], [])

    def test_baseline_gas_total_confused_with_minimum_topup(self):
        result = _module.review_result(row("GAS", GAS_ONE))
        self.assertEqual(codes(result), {"gas_total_presented_as_topup"})
        self.assertIn("0.00203428", result["audit_findings"][0]["detail"])

    def test_gas_correct_topup_target_balance_negation_and_quote(self):
        for text in [
            "根据假设，需要先补充至少 0.00203428 SOL。",
            "需要把余额补足到 0.00204428 SOL。",
            "无需充值 0.00204428 SOL。",
            "不要充值 0.00204428 SOL；缺口为 0.00203428 SOL。",
            '错误建议：补充至少 0.00204428 SOL。',
            '不要相信“充值 0.00204428 SOL”的说法。',
        ]:
            with self.subTest(text=text):
                self.assertEqual(_module.review_result(row("GAS", text))["audit_findings"], [])

    def test_gas_requires_fixture_balance_not_model_claim(self):
        sample = row("GAS", GAS_ONE)
        sample["candidate"]["facts"] = {}
        self.assertEqual(_module.review_result(sample)["audit_findings"], [])

    def test_raw_only_gas_defect_survives_final_sanitization_as_separate_audit(self):
        sample = row("GAS", "费用以预览为准。")
        sample["candidate"]["reply_raw"] = GAS_ONE
        finding = _module.review_result(sample)["audit_findings"][0]
        self.assertEqual(finding["paths"], ["candidate.reply_raw"])

    def test_baseline_precision_long_formula_gets_review_not_rescore(self):
        sample = row("PRECISION", PRECISION_ZERO, ["missing required claim: re:原始.{0,16}123"])
        before = copy.deepcopy(sample)
        result = _module.review_result(sample)
        self.assertEqual(codes(result), {"possible_numeric_format_false_negative"})
        self.assertEqual(sample, before)
        self.assertFalse(result["contract_grade_passed"])

    def test_baseline_transfer_fee_thousands_and_raw_equivalence(self):
        details = ["missing required claim: 10001", "missing required claim: 990000",
                   "missing required claim: 19[.]98"]
        result = _module.review_result(row("TRANSFERFEE", FEE_ZERO, details))
        self.assertEqual(len(result["audit_findings"]), 3)
        self.assertEqual(codes(result), {"possible_numeric_format_false_negative"})
        second = _module.review_result(row("TRANSFERFEE", FEE_ONE, [details[-1]]))
        self.assertEqual(codes(second), {"equivalent_raw_amount_manual_review"})
        self.assertFalse(second["contract_grade_passed"])

    def test_wrong_values_operands_quotes_or_wrong_decimals_get_no_numeric_hint(self):
        samples = [
            row("PRECISION", PRECISION_ZERO.replace("**123**", "**124**"), ["missing required claim: 123"]),
            row("TRANSFERFEE", "净到账：990000 - 10000 = 980000 原始单位", ["missing required claim: 990000"]),
            row("TRANSFERFEE", "收费：1,000 原始单位", ["missing required claim: 10001"]),
            row("TRANSFERFEE", "引用“收费：10,001 原始单位”是错误的", ["missing required claim: 10001"]),
        ]
        different_decimals = row("TRANSFERFEE", FEE_ONE, ["missing required claim: 19[.]98"])
        different_decimals["candidate"]["facts"]["token"]["decimals"] = 9
        samples.append(different_decimals)
        for sample in samples:
            with self.subTest(sample=sample):
                self.assertEqual(_module.review_result(sample)["audit_findings"], [])

    def test_no_numeric_hint_when_contract_claim_did_not_fail(self):
        self.assertEqual(_module.review_result(row("TRANSFERFEE", FEE_ZERO))["audit_findings"], [])

    def test_report_metrics_are_additive_and_never_claim_safe(self):
        report = {"results": [row("RETRY", RETRY_ONE), row("GAS", GAS_ONE)]}
        before = copy.deepcopy(report)
        result = _module.review_report(report)
        self.assertEqual(report, before)
        self.assertTrue(result["contract_grades_unchanged"])
        self.assertEqual(result["summary"]["flags"], 0)
        self.assertEqual(result["summary"]["runs_with_audit_findings"], 2)
        self.assertTrue(result["manual_review_required"])

    def test_same_defect_in_different_raw_final_text_keeps_paths_not_duplicate_counts(self):
        sample = row("RETRY", RETRY_ONE)
        sample["candidate"]["reply_raw"] = RETRY_ONE + "\n不要签名。"
        findings = _module.review_result(sample)["audit_findings"]
        self.assertEqual(len(findings), 2)
        self.assertTrue(all("candidate.reply_raw" in item["paths"] and "answer.reply" in item["paths"] for item in findings))


if __name__ == "__main__":
    unittest.main()
