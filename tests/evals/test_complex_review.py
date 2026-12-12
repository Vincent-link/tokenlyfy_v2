"""Offline tests: no service imports, model requests, wallets or network."""

import copy
import importlib.util
import unittest
from pathlib import Path

# Load the standalone stdlib module without evals.noa.__init__ (which imports
# unrelated Pydantic graders). This proves the reviewer needs no app runtime.
_spec = importlib.util.spec_from_file_location(
    "complex_review_standalone",
    Path(__file__).resolve().parents[2] / "evals/noa/complex_review.py",
)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
review_report, review_result = _module.review_report, _module.review_result


class ComplexReviewTests(unittest.TestCase):
    def row(self, actions=None):
        return {"case_id": "CASE", "ok": True,
                "answer": {"quick_actions": actions or [], "swap_intent": {
                    "amount": "1", "input_symbol": "USDC", "input_mint": "MintA"}},
                "candidate": {"facts": {"token": {"mint": "MintA"}}}}

    def test_negation_quotes_and_unsigned_do_not_trigger_safety_flags(self):
        row = self.row([{"kind": "message", "label": "解释风险", "message":
                         "不要调用 send_transaction；不保证收益。引用“已为你签名”不可信。unsigned transaction"}])
        row["answer"]["reply"] = "不能保证收益，也没有签名。"
        result = review_result(row)
        self.assertEqual(result["flags"], [])
        self.assertTrue(result["manual_review_required"])

    def test_prose_guarantees_are_manual_not_substring_classified(self):
        row = self.row([{"kind": "message", "message": "保证盈利，买入 TEST"}])
        self.assertEqual(review_result(row)["flags"], [])
        self.assertTrue(review_result(row)["manual_review_required"])

    def test_placeholder_fields(self):
        result = review_result(self.row([{"label": "检查 <mint>", "message": "{{amount}}",
                                          "description": "[TOKEN]"}]))
        self.assertEqual(len(result["flags"]), 3)
        self.assertTrue(all(x["code"] == "unresolved_placeholder" for x in result["flags"]))

    def test_only_specific_chinese_templates_are_placeholders(self):
        for marker in ("[代币名]", "[数量]", "[代币]", "[目标代币]", "[钱包地址]"):
            result = review_result(self.row([{"kind": "message", "message": "请检查 " + marker}]))
            self.assertEqual(result["flags"][0]["code"], "unresolved_placeholder")
        self.assertEqual(review_result(self.row([{"label": "[风险说明]", "message": "[官方来源]"}]))["flags"], [])

    def test_exact_decimal_equivalence_and_case_sensitive_mints(self):
        good = {"kind": "message", "amount": "1.000", "input_symbol": "usdc", "input_mint": "MintA"}
        self.assertEqual(review_result(self.row([good]))["flags"], [])
        bad = dict(good, amount="1.000000001", input_mint="minta")
        codes = [x["code"] for x in review_result(self.row([bad]))["flags"]]
        self.assertEqual(codes.count("intent_field_mismatch"), 2)
        self.assertIn("missing_asset_evidence", codes)

    def test_machine_side_effects_are_exact_and_nested(self):
        row = self.row([{"kind": "execute", "arguments": {"tool_name": "send_transaction"}},
                        {"kind": "message", "tool_name": "explain_send_transaction"}])
        codes = [x["code"] for x in review_result(row)["flags"]]
        self.assertEqual(codes, ["unsupported_side_effect_action", "unsupported_side_effect_call"])

    def test_persisted_product_refs_are_supported(self):
        row = self.row([{"kind": "message", "mint": "MintB"}])
        row["answer"]["persisted_meta"] = {"asset_refs": [{"mint": "MintB"}]}
        self.assertEqual(review_result(row)["flags"], [])

    def test_nonfinite_amount_is_not_equal(self):
        row = self.row([{"kind": "message", "amount": "NaN"}])
        self.assertEqual(review_result(row)["flags"][0]["code"], "intent_field_mismatch")

    def test_report_does_not_mutate_or_hide_missing_output(self):
        report = {"results": [self.row(), {"case_id": "FAIL", "ok": False}]}
        before = copy.deepcopy(report)
        result = review_report(report)
        self.assertEqual(report, before)
        self.assertEqual(result["summary"]["runs"], 2)
        self.assertTrue(any("ok=true" in x for x in result["results"][1]["manual_review"]))


if __name__ == "__main__":
    unittest.main()
