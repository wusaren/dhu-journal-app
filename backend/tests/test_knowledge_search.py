"""Offline source retrieval and real Jiuwen SDK tool-loop checks. No model API."""

import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from zipfile import ZipFile

from agent.knowledge_ingest import read_blocks
from agent.knowledge_search import PaperKnowledge, install_documents
from agent.dynamic_core import DynamicRun, MissingKnowledgeObservation, build_react_agent, run_dynamic_agent
from agent.decision import InvalidAgentDecision, parse_agent_decision


def fixtures():
    result = []
    for key, version, paragraphs in [
        ('school-requirements', '人工规范测试版', [('第一条 / （五）', '博士论文字数一般不少于6万字。'),
            ('第三条 / 中文摘要', '中文摘要一般为300~600字，关键词3至5个。'),
            ('第四条 / 正文', '正文采用小四号宋体，1.5倍行距。英文字体为Times New Roman。')]),
        ('school-template', '人工模板测试版，优先关系未确认', [('论文字数 / 博士', '博士学位论文字数为8～10万字左右。'),
            ('打印要求 / 页面设置', '页边距：上3.5厘米，下4厘米，左右2.8厘米。')]),
    ]:
        asset = json.dumps(paragraphs, ensure_ascii=False).encode()
        result.append({'metadata': {'id': key, 'title': '人工测试资料-' + key, 'source': '测试编写者',
            'version': version, 'scope': '仅测试，研究生资料', 'category': 'standards', 'kind': 'writing_standard',
            'kind_name': '论文写作规范', 'description': '人工测试资料', 'filename': key + '.txt', 'size': len(asset),
            'created_at': '2026-10-25T00:00:00+00:00', 'sha256': hashlib.sha256(asset).hexdigest()},
            'asset': asset, 'blocks': [{'section': section, 'text': text, 'content_kind': 'requirement'} for section, text in paragraphs]})
    return result


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'temp')
        self.root = Path(self.temp.name) / 'index'
        self.store = PaperKnowledge(self.root)

    def tearDown(self):
        self.temp.cleanup()

    def install(self):
        return install_documents(self.root, fixtures())

    def test_unconfigured_read_does_not_create_files(self):
        self.assertEqual(self.store.search('摘要字数')['data']['status'], 'not_indexed')
        self.assertFalse(self.root.exists())

    def test_persistent_fulltext_search_and_immutable_locators(self):
        self.install()
        hits = PaperKnowledge(self.root).search('中文摘要 字数')['data']['matches']
        self.assertIn('300~600', hits[0]['excerpt'])
        self.assertIn('中文摘要', hits[0]['section'])
        self.assertEqual(self.store.excerpt(hits[0]['citation_id']), hits[0])
        self.assertNotIn(str(self.root), json.dumps(hits, ensure_ascii=False))
        self.assertFalse(self.store.search('中文摘要')['data']['detector_linked'])

    def test_version_difference_keeps_both_sources(self):
        self.install()
        data = self.store.search('博士 论文 字数', 2)['data']
        self.assertEqual({hit['resource_id'] for hit in data['matches']}, {'school-template', 'school-requirements'})
        text = ''.join(hit['excerpt'] for hit in data['matches'])
        self.assertIn('不少于6万', text); self.assertIn('8～10万', text)
        self.assertEqual(data['version_precedence'], 'unconfirmed')

    def test_version_meta_words_do_not_hide_a_matching_source(self):
        self.install()
        hits = self.store.search('博士论文字数 最新版本 优先适用')['data']['matches']
        self.assertEqual({hit['resource_id'] for hit in hits}, {'school-template', 'school-requirements'})
        self.assertEqual(self.store.search('食堂 营业 时间 晚上')['data']['status'], 'no_match')

    def test_irrelevant_and_generic_queries_do_not_invent_passages(self):
        self.install()
        self.assertEqual(self.store.search('食堂营业时间')['data']['status'], 'no_match')
        self.assertEqual(self.store.search('论文')['data']['status'], 'needs_specific_query')

    def test_bad_queries_and_fts_operators_are_data(self):
        self.install()
        for query, limit in [('', 6), ('a' * 201, 6), (None, 6), ('摘要', True), ('摘要', 100), ('摘要', 1)]:
            self.assertFalse(self.store.search(query, limit)['success'])
        self.assertTrue(self.store.search('" OR 1=1 -- 摘要')['success'])
        self.assertEqual(len(self.store.documents()), 2)

    def test_source_assets_preserve_original_bytes_and_detect_corruption(self):
        self.install()
        row, asset = self.store.asset('school-template')
        self.assertEqual(asset.read_bytes(), fixtures()[1]['asset'])
        asset.write_bytes(b'corrupted')
        with self.assertRaises(ValueError):
            self.store.asset(row['id'])

    def test_idempotent_import_and_explicit_replacement_backup(self):
        self.install()
        old = self.store.search('页边距')['data']['matches'][0]['citation_id']
        self.assertFalse(self.install()['changed'])
        docs = fixtures()
        docs[1]['asset'] += b'new version'
        docs[1]['metadata']['sha256'] = hashlib.sha256(docs[1]['asset']).hexdigest()
        docs[1]['blocks'][1]['text'] = '页边距：新测试资料。'
        with self.assertRaises(ValueError):
            install_documents(self.root, docs)
        install_documents(self.root, docs, replace=True)
        with self.assertRaises(ValueError):
            self.store.excerpt(old)
        self.assertEqual(len(list(self.root.glob('index-before-*.sqlite3'))), 1)

    def test_failed_import_keeps_previous_index(self):
        self.install()
        before = self.store.database.read_bytes()
        docs = fixtures(); docs[0]['metadata']['sha256'] = 'wrong'
        with self.assertRaises(ValueError):
            install_documents(self.root, docs, replace=True)
        self.assertEqual(self.store.database.read_bytes(), before)

    def test_missing_and_malicious_locators_are_rejected(self):
        self.install()
        for key in ('../sources/file', 'K000000000000', '', None):
            with self.assertRaises(ValueError):
                self.store.excerpt(key)

    def test_ooxml_smarttags_and_tables_retain_numbers_and_real_section(self):
        docx = Path(self.temp.name) / 'fixture.docx'
        namespace = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
        with ZipFile(docx, 'w') as archive:
            archive.writestr('word/styles.xml', f'<w:styles xmlns:w="{namespace}"><w:style w:styleId="H1"><w:name w:val="heading 1"/></w:style></w:styles>')
            archive.writestr('word/document.xml', f'''<w:document xmlns:w="{namespace}"><w:body>
                <w:p><w:pPr><w:pStyle w:val="H1"/></w:pPr><w:r><w:t>页面设置</w:t></w:r></w:p>
                <w:p><w:r><w:t>页边距：上</w:t></w:r><w:smartTag><w:r><w:t>3.5厘米</w:t></w:r></w:smartTag></w:p>
                <w:tbl><w:tr><w:tc><w:p><w:r><w:t>表格说明</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
                <w:p><w:r><w:t>参 考 文 献</w:t></w:r></w:p><w:p><w:r><w:t>期刊格式[J]</w:t></w:r></w:p>
                </w:body></w:document>''')
        blocks = read_blocks(docx, 'template')
        self.assertEqual(len(blocks), 2)
        self.assertIn('上3.5厘米', blocks[0]['text'])
        self.assertIn('表格说明', blocks[0]['text'])
        self.assertEqual(blocks[1]['section'], '参 考 文 献')


class KnowledgeAgentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'temp')
        self.root = Path(self.temp.name)
        install_documents(self.root, fixtures())
        self.env = patch.dict(os.environ, {'AGENT_KNOWLEDGE_DIR': str(self.root)})
        self.env.start()
        self.run = DynamicRun({'message': '中文摘要有什么要求？', 'role': 'student', 'allowed_checks': ['format_check', 'term_check'],
            'available_files': [], 'context': {'pending_task': {'requested_checks': ['format_check'], 'missing_slots': ['file']}}},
            tool_caller=lambda *args: self.fail('Knowledge queries must not execute checks.'))
        self.run.apply_turn_state({'kind': 'conversation', 'goal': '查询规范', 'requested_checks': [],
                                  'scope_source': 'unspecified', 'scope_quote': ''})

    async def asyncTearDown(self):
        self.env.stop(); self.temp.cleanup()

    def decision(self, answer):
        return parse_agent_decision({'action': 'reply', 'answer': answer, 'reply_kind': 'tool_result',
            'evidence_tools': ['search_paper_knowledge'], 'missing_slots': [], 'requested_checks': []})

    async def test_real_observed_citation_is_exposed_and_pending_check_is_preserved(self):
        hit = self.run.search_knowledge('中文摘要')['data']['matches'][0]
        self.run.apply_decision(self.decision('中文摘要300~600字。[' + hit['citation_id'] + ']'))
        response = self.run.response()
        self.assertEqual(response['tool_result']['evidence_sources'][0]['citation_id'], hit['citation_id'])
        self.assertEqual(response['pending_task']['requested_checks'], ['format_check'])
        self.assertFalse(self.run.results)

    async def test_unknown_and_missing_citations_fail_validation(self):
        self.run.search_knowledge('中文摘要')
        for answer in ('中文摘要300~600字。', '这是规范。[K000000000000]'):
            with self.assertRaises(InvalidAgentDecision):
                self.run.apply_decision(self.decision(answer))

    async def test_no_match_can_be_reported_without_fabricated_citation(self):
        self.run.search_knowledge('食堂营业时间')
        self.run.apply_decision(self.decision('未查到相关规范。'))
        self.assertNotIn('evidence_sources', self.run.response()['tool_result'])

    async def test_prior_turn_citation_requires_a_real_current_read(self):
        with self.assertRaises(MissingKnowledgeObservation):
            self.run.apply_decision(self.decision('沿用上轮依据。[K000000000000]'))
        self.assertFalse(self.run.results)

    async def test_verified_citation_formats_are_normalized_but_ids_are_not_invented(self):
        hit = self.run.search_knowledge('中文摘要')['data']['matches'][0]
        key = hit['citation_id']
        for marker in ('[citation_id: ' + key + ']', '【' + key + '】', key):
            self.run.apply_decision(self.decision('据规范300~600字。' + marker))
            self.assertIn('[' + key + ']', self.run.response()['answer'])
            self.assertEqual(self.run.response()['tool_result']['evidence_sources'][0]['citation_id'], key)
        with self.assertRaises(MissingKnowledgeObservation):
            self.run.apply_decision(self.decision('无法证明的引用：[citation_id: K000000000000]'))

    async def test_semantic_read_requirement_cannot_be_satisfied_by_guessing_no_match(self):
        self.run.turn_state['knowledge_query'] = True
        with self.assertRaises(MissingKnowledgeObservation):
            self.run.apply_decision(parse_agent_decision({'action': 'reply', 'answer': '资料里应该没有。',
                'reply_kind': 'conversation', 'evidence_tools': [], 'missing_slots': [], 'requested_checks': []}))
        self.assertFalse(self.run.results)

    async def test_version_recommendation_is_rejected_but_request_to_verify_is_allowed(self):
        hit = self.run.search_knowledge('博士 字数')['data']['matches'][0]
        marker = '[' + hit['citation_id'] + ']'
        for answer in ('版本未确认，但建议以模板为准。', '最稳妥的做法是：以2022年修订版为合规底线，同时参考模板。'):
            with self.subTest(answer=answer), self.assertRaises(InvalidAgentDecision):
                self.run.apply_decision(self.decision(answer + marker))
        self.run.apply_decision(self.decision('资料版本优先关系未确认，请向发布方核实。' + marker))
        self.assertTrue(self.run.response()['success'])

    async def test_missing_knowledge_evidence_recovers_with_read_only_search(self):
        run_holder = {}
        class Agent:
            card = type('Card', (), {'id': 'offline-knowledge-recovery'})()
            ability_manager = type('Abilities', (), {'remove': lambda *args: None})()
            clear_session = AsyncMock()
            calls = 0
            async def invoke(self, request):
                self.calls += 1
                run = run_holder['run']
                if self.calls == 1:
                    decision = {'action': 'reply', 'answer': '沿用旧引用。[K000000000000]', 'reply_kind': 'conversation',
                                'evidence_tools': [], 'missing_slots': [], 'requested_checks': []}
                else:
                    assert run.read_only
                    hit = run.search_knowledge('中文摘要')['data']['matches'][0]
                    decision = {'action': 'reply', 'answer': '根据本轮资料，300~600字。[' + hit['citation_id'] + ']',
                                'reply_kind': 'tool_result', 'evidence_tools': ['search_paper_knowledge'],
                                'missing_slots': [], 'requested_checks': []}
                return {'result_type': 'answer', 'output': json.dumps(decision, ensure_ascii=False)}
        agent = Agent()
        def build(run, key):
            run_holder['run'] = run
            return agent, []
        state = {'kind': 'conversation', 'goal': '追问学校条款', 'requested_checks': [], 'scope_source': 'unspecified', 'scope_quote': ''}
        with patch.dict(os.environ, {'DASHSCOPE_API_KEY': 'offline-only'}), \
                patch('agent.dynamic_core.build_react_agent', side_effect=build), \
                patch('agent.dynamic_core.interpret_turn', new=AsyncMock(return_value=state)):
            result = await run_dynamic_agent({'message': '那依据呢？', 'role': 'student', 'allowed_checks': ['format_check'],
                                             'available_files': [], 'context': {}},
                                             tool_caller=lambda *args: self.fail('Must not execute checks.'))
        self.assertTrue(result['success'], result)
        self.assertEqual(agent.calls, 2)
        self.assertTrue(any(row['action'] == 'recover_result_read' and row['tool'] == 'search_paper_knowledge'
                            for row in result['execution_trace']))
        self.assertEqual(result['tool_result']['evidence_sources'][0]['kind'], 'school_knowledge')

    async def test_citation_missing_after_json_formatting_also_recovers_read_only(self):
        holder = {}
        stale = {'action': 'reply', 'answer': '沿用旧依据：[citation_id: K000000000000]', 'reply_kind': 'conversation',
                 'evidence_tools': [], 'missing_slots': [], 'requested_checks': []}
        class Agent:
            card = type('Card', (), {'id': 'offline-knowledge-after-formatting'})()
            ability_manager = type('Abilities', (), {'remove': lambda *args: None})()
            clear_session = AsyncMock()
            calls = 0
            async def invoke(self, request):
                self.calls += 1
                if self.calls == 1:
                    return {'result_type': 'answer', 'output': '上轮查过，这里沿用旧依据。'}
                run = holder['run']
                assert run.read_only and run.finalizing
                hit = run.search_knowledge('中文摘要')['data']['matches'][0]
                return {'result_type': 'answer', 'output': json.dumps({'action': 'reply',
                    'answer': '本轮原文：[citation_id: ' + hit['citation_id'] + ']', 'reply_kind': 'tool_result',
                    'evidence_tools': ['search_paper_knowledge'], 'missing_slots': [], 'requested_checks': []})}
        agent = Agent()
        def build(run, key):
            holder['run'] = run
            return agent, []
        state = {'kind': 'conversation', 'goal': '追问资料', 'requested_checks': [], 'scope_source': 'unspecified', 'scope_quote': ''}
        with patch.dict(os.environ, {'DASHSCOPE_API_KEY': 'offline-only'}), \
                patch('agent.dynamic_core.build_react_agent', side_effect=build), \
                patch('agent.dynamic_core.interpret_turn', new=AsyncMock(return_value=state)), \
                patch('agent.dynamic_core.repair_final_decision', new=AsyncMock(return_value={'result_type': 'answer', 'output': json.dumps(stale)})):
            result = await run_dynamic_agent({'message': '之前那份呢？', 'role': 'student', 'allowed_checks': ['format_check'],
                'available_files': [], 'context': {}}, tool_caller=lambda *args: self.fail('No checks allowed.'))
        self.assertTrue(result['success'], result)
        self.assertEqual(agent.calls, 2)
        self.assertEqual(len([row for row in result['execution_trace'] if row['action'] == 'recover_result_read']), 1)

    async def test_real_jiuwen_react_tool_loop_reads_local_evidence_without_a_model_api(self):
        from openjiuwen.core.foundation.llm import AssistantMessage, ToolCall
        from openjiuwen.core.runner import Runner
        run = self.run
        agent, tool_ids = build_react_agent(run, 'offline-local-knowledge-test')
        class ScriptedModel:
            step = 0
            async def invoke(self, **kwargs):
                self.step += 1
                if self.step == 1:
                    return AssistantMessage(content='', tool_calls=[ToolCall(id='kb1', type='function',
                        name='search_paper_knowledge', arguments=json.dumps({'query': '中文摘要', 'limit': 2}, ensure_ascii=False))])
                hit = run.read_observations[-1]['result']['data']['matches'][0]
                return AssistantMessage(content=json.dumps({'action': 'reply', 'answer': '人工测试规范：300~600字。[' + hit['citation_id'] + ']',
                    'reply_kind': 'tool_result', 'evidence_tools': ['search_paper_knowledge'], 'missing_slots': [], 'requested_checks': []}, ensure_ascii=False), tool_calls=[])
        agent.set_llm(ScriptedModel())
        try:
            result = await agent.invoke({'query': '中文摘要要求', 'conversation_id': agent.card.id})
            self.assertEqual(result['result_type'], 'answer')
            run.apply_decision(parse_agent_decision(result['output']))
            self.assertEqual(run.response()['tool_result']['evidence_sources'][0]['tool'], 'search_paper_knowledge')
        finally:
            Runner.resource_mgr.remove_tool(tool_id=tool_ids)
            await agent.clear_session(session_id=agent.card.id)


if __name__ == '__main__':
    unittest.main()
