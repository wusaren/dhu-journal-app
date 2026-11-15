import unittest

from agent.answer_evidence import audit_answer, audit_decision_report, extract_answer_evidence, observed_document_pages


class AnswerEvidenceTests(unittest.TestCase):
    def test_observed_unsupported_offer_is_flagged(self):
        answer = "如需查看更详细的失败说明（例如具体位置、原文片段或更多模块结果），我可为您分页调取明细。"
        self.assertEqual(audit_answer(answer)[0]["code"], "unsupported_paper_access")
        self.assertEqual(audit_answer("也可以给出准确页码。", {})[0]["code"], "unsupported_paper_access")
        self.assertEqual(audit_answer("可以提供标题原文。", {})[0]["code"], "unsupported_paper_access")

    def test_limitation_and_real_page_offer_are_not_flagged(self):
        for answer in ("不能查看原文片段，只能分页查询已保存的诊断说明。", "当前无法提供准确页码。",
                       "如需查看原文片段，请打开原稿自行核对。", "如需查看下一条诊断说明，可以继续分页。",
                       "检测报告记录问题出现在第 2 页。"):
            with self.subTest(answer=answer):
                self.assertEqual(audit_answer(answer), [])

    def test_rule_counts_and_diagnostic_page_counts_are_independent(self):
        evidence = {"format_counts": {"total_checks": 5, "failed_checks": 1},
                    "format_pages": [{"returned_count": 1, "total_items": 2}]}
        good = "共检查 5 项规则，1 项未通过。本页返回 1 条，共 2 条标题模块相关诊断说明。"
        self.assertEqual(audit_answer(good, evidence), [])
        bad = "共检查 2 项规则，2 项未通过。本页返回 2 条，共 1 条诊断说明。"
        self.assertEqual({issue["code"] for issue in audit_answer(bad, evidence)},
                         {"incorrect_total_checks", "incorrect_failed_checks", "incorrect_returned_count", "incorrect_total_items"})
        self.assertEqual(audit_answer(bad), [])

    def test_document_location_requires_an_observed_page_not_a_pagination_number(self):
        evidence = {"document_pages": []}
        self.assertEqual(audit_answer("请打开原稿，查看第一页主标题。", evidence)[0]["code"], "unsupported_document_page")
        answer = "建议您直接打开《synthetic-old.docx》文件，在第一页手动查看标题原文，并按上述两项问题进行修改。"
        self.assertEqual(audit_answer(answer, evidence)[0]["code"], "unsupported_document_page")
        self.assertEqual(audit_answer("如需确认，请直接查阅《synthetic-old》原文第一页标题区域。", evidence)[0]["code"],
                         "unsupported_document_page")
        self.assertEqual(audit_answer("可以继续查看第 2 页诊断明细。", evidence), [])
        self.assertEqual(audit_answer("请查看检测报告的第 2 页。", evidence), [])
        self.assertEqual(audit_answer("未能确认问题出现在第 2 页。", evidence), [])
        evidence["document_pages"] = observed_document_pages(["检测器报告标题位于第 1 页。"])
        self.assertEqual(audit_answer("按检测器记录，标题位于第一页。", evidence), [])

    def test_only_structured_counts_are_extracted_from_successful_results(self):
        source = {"format_check": {"success": True, "data": {"summary": {"total_checks": 5, "failed_checks": 1},
                   "results": {"title": "excluded content"}}}, "detail_pages": [
                   {"item_unit": "diagnostic_message", "module": "Title", "offset": 0, "returned_count": 1, "total_items": 2},
                   {"item_unit": "candidate_term", "total_items": 99}]}
        self.assertEqual(extract_answer_evidence(source), {"format_counts": {"total_checks": 5, "failed_checks": 1},
                         "format_pages": [{"module": "Title", "offset": 0, "returned_count": 1, "total_items": 2}]})
        source["format_check"]["success"] = False
        self.assertEqual(extract_answer_evidence(source)["format_counts"], {})

    def test_legacy_report_audits_promises_without_assuming_count_evidence(self):
        answer = "我能提供原文摘录。"
        report = {"results": [{"case_id": "legacy", "turns": [
            {"turn": 1, "actual": {"answer": answer, "turn_state": {"kind": "conversation"}}},
            {"turn": 2, "actual": {"answer": answer, "turn_state": {"kind": "result_followup"},
                                   "tool_actions": ["get_result_details"]}}]}]}
        audit = audit_decision_report(report)
        self.assertEqual((audit["evaluated_turns"], audit["count_evidence_turns"], audit["flagged_turns"]), (1, 0, 1))
        self.assertEqual(audit["results"][0]["turn"], 2)
