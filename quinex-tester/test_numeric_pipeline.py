import json
import os
import unittest
from unittest.mock import patch

from candidate_extractors import adapt_chinese
from claim_compare import compare_claims, _field_match
from llm_claim_structurer import _sanitize_claims
from llm_semantic_matcher import _sanitize_result
from numeric_pipeline import compare_texts
from paper_sections import split_paper


def run_local(a, b, **kwargs):
    with patch("numeric_pipeline.extract_candidates", side_effect=lambda texts, _: [
            adapt_chinese(text, {}) for text in texts]):
        return compare_texts(dict(textA=a, textB=b, language="zh", **kwargs))


class NumericPipelineTests(unittest.TestCase):
    def test_paper_sections_stop_at_keywords_methods_and_conclusion(self):
        paper = ("题目\r\n摘 要：拉伸强度为 450 MPa。\r\n关键词：合金；强度\r\n正文\r\n"
                 "1 引言\r\n研究背景。\r\n2 材料与方法\r\n175 ℃ 保温。\r\n"
                 "3.结果与讨论\r\n拉伸强度为 462.5 MPa。\r\n4 结论\r\n复测强度为 480 MPa。")
        self.assertEqual(split_paper(paper, "zh"), ("拉伸强度为 450 MPa。", "拉伸强度为 462.5 MPa。"))

    def test_paper_sections_support_english_headings(self):
        paper = "Title\nAbstract: Strength was 450 MPa.\nKeywords: alloy\n1 Introduction\nContext.\n2 Results and Discussion\nStrength was 462.5 MPa.\n3 Conclusions\nDone."
        self.assertEqual(split_paper(paper, "en"), ("Strength was 450 MPa.", "Strength was 462.5 MPa."))

    def test_paper_sections_do_not_guess_missing_or_oversized_sections(self):
        with self.assertRaisesRegex(ValueError, "未定位"):
            split_paper("摘要：有摘要，但没有结果章节。", "zh")
        with self.assertRaisesRegex(ValueError, "6000"):
            split_paper("摘要：结论。\n结果与讨论\n" + "测" * 6001, "zh")

    def test_paper_input_compares_only_the_extracted_sections(self):
        paper = ("摘要：浓度为 1 mg/L。\n2 材料与方法\n温度为 25 ℃。\n"
                 "3 结果与分析\n浓度为 2 mg/L。\n4 结论\n测量完成。")
        with patch("numeric_pipeline.extract_candidates", side_effect=lambda texts, _: [
                adapt_chinese(text, {}) for text in texts]) as extract:
            result = compare_texts(dict(paperText=paper, language="zh"))
        self.assertEqual(extract.call_args.args[0], ["浓度为 1 mg/L。", "浓度为 2 mg/L。"])
        self.assertEqual(result["scope"], "paper_sections")
        self.assertEqual(result["comparison"]["matches"][0]["diff"], 1)

    def test_verified_span_and_rule_source_are_distinct(self):
        text = "强度为 450 MPa，温度为 25 ℃。"
        start = text.index("450")
        result = adapt_chinese(text, {"强度": [{"text": "450 MPa", "start": start,
            "end": start + 7, "probability": .98}], "温度": [
            {"text": "错位证据", "start": text.index("25"), "end": text.index("25") + 2, "probability": .99}]})
        self.assertEqual([item["candidate_source"] for item in result["items"]], ["uie", "rule"])
        self.assertEqual((result["uie_count"], result["rule_count"]), (1, 1))

    def test_differences_are_local_and_same_sentence_only(self):
        a = "试样甲的强度为 450 MPa。试样甲的弹性模量为 72 GPa。试样甲的伸长率为 12.50%。"
        b = a.replace("450", "462.5").replace("12.50", "12.51")
        result = run_local(a, b)
        self.assertEqual(result["mode"], "local_exact")
        self.assertEqual([row["status"] for row in result["comparison"]["matches"]],
                         ["numeric_mismatch", "exact_match", "near_mismatch"])
        self.assertEqual(result["comparison"]["matches"][0]["diff"], 12.5)
        self.assertFalse(result["llm"]["used"])

    def test_different_object_or_unit_does_not_yield_numeric_verdict(self):
        for b in ("试样乙的强度为 450 MPa。", "试样甲的强度为 450 Pa。"):
            result = run_local("试样甲的强度为 450 MPa。", b)
            self.assertEqual(result["comparison"]["summary"]["matched"], 0)

    def test_duplicate_sentences_are_not_guessed(self):
        a = "强度为 450 MPa。强度为 460 MPa。"
        b = "强度为 450 MPa。"
        self.assertEqual(run_local(a, b)["comparison"]["summary"]["matched"], 0)

    def test_range_and_multiple_values_need_review(self):
        result = run_local("强度为 10–20 MPa。", "强度为 15 MPa。")
        self.assertEqual(result["comparison"]["summary"]["matched"], 0)
        self.assertTrue(all(item["needs_review"] for item in result["claims"]["A"]))

    def test_no_false_equal_chinese_fields(self):
        self.assertFalse(_field_match("拉伸强度", "断裂伸长率", "property"))

    def test_zero_baseline_serializes(self):
        result = run_local("检出率为 0%。", "检出率为 5%。")
        self.assertIsNone(result["comparison"]["matches"][0]["relative_diff"])
        json.dumps(result, allow_nan=False)

    def test_local_lane_does_not_call_bailian(self):
        with patch.dict(os.environ, {"DASHSCOPE_API_KEY": "test-only"}), \
             patch("numeric_pipeline.structure_claims_with_llm") as llm:
            run_local("浓度为 1 mg/L。", "浓度为 2 mg/L。")
        llm.assert_not_called()

    def test_qwen_cannot_replace_original_number_and_unit(self):
        raw = adapt_chinese("浓度为 1 mg/L。", {})["items"]
        claims = _sanitize_claims([{"source_index": 0, "value": 500, "raw_value": "500 g",
                                   "unit": "g", "claim_role": "result_value"}], raw, "A")
        self.assertEqual((claims[0]["value"], claims[0]["unit"], claims[0]["raw_value"]),
                         (1, "mg/L", "1 mg/L"))

    def test_incompatible_units_are_review_only_even_with_semantic_pair(self):
        a = [{"index": 0, "value": 1, "unit": "MPa"}]
        b = [{"index": 0, "value": 1, "unit": "mPa"}]
        pair = {"a_index": 0, "b_index": 0, "score": 1, "same_property": True,
                "same_material": True, "same_condition": True}
        result = compare_claims(a, b, semantic_pairs=[pair], allowed_pairs={(0, 0)}, strict_units=True)
        self.assertEqual(result["matches"][0]["status"], "ambiguous_match")
        self.assertIsNone(result["matches"][0]["diff"])

    def test_semantic_string_false_not_promoted(self):
        pair = {"a_index": 0, "b_index": 0, "score": .99, "same_condition": "false"}
        result = _sanitize_result({"pairs": [pair]}, [{"index": 0}], [{"index": 0}])
        self.assertFalse(result["pairs"][0]["same_condition"])

    def test_small_nonzero_delta_is_not_exact_equality(self):
        result = run_local("浓度为 1e-12 mg/L。", "浓度为 2e-12 mg/L。")
        row = result["comparison"]["matches"][0]
        self.assertEqual(row["status"], "near_mismatch")
        self.assertNotEqual(row["diff"], 0)

    def test_chinese_qwen_branch_preserves_extracted_values_and_computes_delta(self):
        def structure(_, raw, side):
            return _sanitize_claims([{"source_index": 0, "value": 999, "unit": "g",
                "property": "拉伸强度", "claim_role": "result_value"}], raw, side)

        pair = {"a_index": 0, "b_index": 0, "score": .95, "same_property": True,
                "same_material": True, "same_condition": True}
        with patch.dict(os.environ, {"DASHSCOPE_API_KEY": "test-only"}), \
             patch("numeric_pipeline.structure_claims_with_llm", side_effect=structure), \
             patch("numeric_pipeline.semantic_match_claims_with_llm", return_value={"pairs": [pair]}):
            result = run_local("试样甲的拉伸强度为 450 MPa。", "测得试样甲拉伸强度 462.5 MPa。", useLLM=True)
        self.assertEqual(result["mode"], "qwen")
        self.assertTrue(result["llm"]["semantic_matcher_used"])
        self.assertEqual(result["comparison"]["matches"][0]["diff"], 12.5)

    def test_failed_semantic_call_has_explicit_local_fallback(self):
        with patch.dict(os.environ, {"DASHSCOPE_API_KEY": "test-only"}), \
             patch("numeric_pipeline.structure_claims_with_llm", side_effect=RuntimeError("private")):
            result = run_local("浓度为 1 mg/L。", "浓度为 2 mg/L。", useLLM=True)
        self.assertEqual(result["mode"], "local_exact")
        self.assertFalse(result["llm"]["used"])
        self.assertNotIn("private", result["llm"]["error"])


if __name__ == "__main__":
    unittest.main()
