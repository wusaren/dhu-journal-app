import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from agent.single_report_reader import explain
from agent.task_context import workspace_snapshot


class SingleReportTest(unittest.TestCase):
    def read(self, kind, data, question='这次有哪些问题？', misuse=None, **fields):
        ref = 'a' * 32 + '-7-' + kind
        record = dict(kind=kind, id=ref, title='论文', formatProfile='master_thesis', status='completed', **fields)
        if misuse:
            record.update(misuse)
        calls = []
        def lookup(owner, key):
            calls.append((owner, key))
            return dict(record=record, result=dict(success=True, data=data))
        out = explain(8, ref, question, lookup)
        self.assertEqual(calls, [(8, ref)])
        return out[:2]

    def test_format_scope_skips_and_details(self):
        ok, answer = self.read('format', {'results':{'Title':{'checks':{
            '缩进':{'ok':False,'messages':['期望 0，实际 2']}, '跳过项':{'skipped':True}, '达标项':{'ok':True}}},
            'Table':{'checks':{'其他模块内容':{'ok':False}}}}}, total=2, failed=1, modules=['Title'])
        self.assertTrue(ok)
        self.assertIn('检测范围：标题', answer)
        self.assertIn('期望 0，实际 2', answer)
        for item in ('跳过项','达标项','其他模块内容','明细不完整'):
            self.assertNotIn(item, answer)

    def test_terms_suspected_only(self):
        _, answer = self.read('terms', {'new_terms':[{'term':'甲'}], 'similar_pairs':[{'term1':'甲','term2':'乙'}]},total=2)
        for part in ('不等于用词错误','甲 / 乙','已保存 1 条'):
            self.assertIn(part,answer)

    def test_named_module_intro_uses_failed_checks_not_whole_report_or_message_count(self):
        data = {'results':{'References':{'checks':{
            '结构':{'ok':False,'messages':['标题后空两行','另一处说明']},
            '标题格式':{'ok':False,'messages':['标题应加粗']},
            '跳过项':{'skipped':True,'ok':False}}},
            'Title':{'checks':{'字体':{'ok':True}}}}}
        def reply(question, scope):
            return self.read('format',data,question,modules=scope,total=29,failed=14)[1].splitlines()[1:]
        for scope in (['References','Title'], ['References']):
            self.assertEqual(reply('参考文献有哪些问题？',scope),
                             ['参考文献有 2 个未通过项。','• 参考文献 › 结构：标题后空两行','• 参考文献 › 标题格式：标题应加粗'])
        self.assertEqual(reply('标题有哪些问题？',['References','Title']), ['标题没有未通过项（0 个）。'])
        self.assertEqual(reply('表格有哪些问题？',['References','Title']), ['本轮未检测表格，没有对应的检查结果。'])
        self.assertIn('本轮共 29 项，未通过 14 项。',reply('这轮有哪些问题？',['References','Title']))
        data['results']['Title']['checks']['字号'] = {'error':'缺少结果'}
        self.assertIn('可核对到 0 个',reply('标题有哪些问题？',['Title'])[0])

    def test_numeric_unpaired_and_both_evidence_types(self):
        _, answer = self.read('numeric', {'comparison':{'summary':{'matched':1,'near_mismatch':1,'numeric_mismatch':0},
            'matches':[{'status':'near_mismatch','claim_a':{'property':'延迟','raw_value':'12 ms'},'claim_b':{'raw_value':'13 ms'}}]},
            'table_comparison':{'summary':{'matched':1,'numeric_mismatch':1,'near_mismatch':0},
            'findings':[{'status':'numeric_mismatch','abstract_value':'15%','cell':'20%','table':2,'row':3,'column':1}]}})
        for part in ('12 ms 对照 13 ms','15% 对照 20%','不计为一致'):
            self.assertIn(part,answer)

    def test_exact_reference_no_fallback(self):
        for change in ({'id':'b'*32+'-7-format'},{'kind':'terms'},{'formatProfile':'english_journal'},{'status':'running'}):
            self.assertFalse(self.read('format',{},misuse=change)[0])
        self.assertFalse(explain(8,'a'*32+'-7-format','问题',lambda *_:None)[0])

    def test_format_pagination_including_existing_replies(self):
        ref = 'a'*32 + '-7-format'
        fields = dict(id=ref, title='论文', status='completed', kind='format', formatProfile='master_thesis',
                      modules=['Title', 'References'], total=27, failed=27)
        def checks(n):
            return {'checks':{str(i):{'ok':False,'messages':[f'错误{i}']} for i in range(n)}}
        data = {'results':{'Title':checks(12), 'References':checks(15)}}
        def ask(question, prior=None):
            return explain(8, ref, question, lambda *_: dict(record=fields, result=dict(success=True,data=data)), prior)
        def bullets(answer):
            return [s for s in answer.splitlines() if s.startswith('• ')]
        _, first, cursor = ask('有哪些问题？')
        _, second, cursor2 = ask('剩下两条是什么？', {'cursor':cursor})
        self.assertEqual((len(bullets(first)),len(bullets(second))),(12,12))
        self.assertFalse(set(bullets(first)) & set(bullets(second)))
        legacy = dict(question='这份的依据是什么？', answer=first.replace('另有 15 项未列出，可继续追问。','另有 15 条，请在本轮报告中查看。'))
        self.assertEqual(ask('还有哪些没有列出？', legacy)[1:], (second,cursor2))
        _, third, done = ask('继续列', {'cursor':cursor2})
        self.assertEqual(len(bullets(third)),3)
        self.assertFalse(set(bullets(second)) & set(bullets(third)))
        whole_done = ask('还有没列出来的吗？', {'cursor':done})[1]
        self.assertEqual(whole_done.splitlines()[1:], ['本轮 27 个未通过项已全部列出。'])
        _, small, scope = ask('参考文献还有哪些问题？')
        self.assertEqual(scope['modules'], ['References'])
        self.assertIn('参考文献有 15 个未通过项。',small)
        self.assertEqual(len(bullets(small)),12)
        self.assertNotIn('• 标题', small)
        _, tail, scoped_done = ask('剩下的呢？',{'cursor':scope})
        self.assertEqual(tail, third)
        self.assertEqual(ask('还有没列出来的吗？',{'cursor':scoped_done})[1].splitlines()[1:],
                         ['本轮「参考文献」 15 个未通过项已全部列出。'])
        for missing in (None, dict(question='有哪些问题？',answer='• 错误的上一页'), {'cursor':dict(cursor,last=['Title','99'])}):
            self.assertIn('无法确认',ask('剩下两条是什么？',missing)[1])

    def test_named_module_replaces_previous_scope_for_next_followup(self):
        from agent.single_report_reader import format_problems

        names = {'References': ['结构', '标题格式'], 'TOC': ['目录格式', '图录格式', '表录格式']}
        record = dict(modules=list(names), status='completed', total=5, failed=5)
        data = {'results': {key: {'checks': {name: {'ok': False, 'messages': ['格式不符']}
                                              for name in checks}} for key, checks in names.items()}}
        prior = None
        for key, label in [('References', '参考文献'), ('TOC', '目录')]:
            with self.subTest(module=key):
                lines, cursor = format_problems(record, data, label + '有哪些问题？', prior)
                self.assertEqual(lines, [f'{label}有 {len(names[key])} 个未通过项。'] +
                                 [f'• {label} › {name}：格式不符' for name in names[key]])
                done, cursor = format_problems(record, data, '还有没列出来的吗？', {'cursor': cursor})
                self.assertEqual(done, [f'本轮「{label}」 {len(names[key])} 个未通过项已全部列出。'])
                prior = {'cursor': cursor}

    def test_completion_count_requires_complete_consistent_evidence(self):
        from agent.single_report_reader import format_problems
        data = {'results':{'Title':{'checks':{'字体':{'ok':True}}}}}
        for status, failed, expected in [('completed',0,'本轮没有未通过项（0 个）。'),
                                         ('completed',2,'无法确认'), ('partial',0,'无法确认')]:
            record = dict(modules=['Title'], status=status, total=1, failed=failed)
            _, cursor = format_problems(record,data,'本轮有哪些问题？',None)
            lines, _ = format_problems(record,data,'还有没列出来的吗？',dict(cursor=cursor))
            self.assertIn(expected, lines[0])
            self.assertFalse(any(line.startswith('• ') for line in lines))

    def test_cursor_is_scoped_to_last_turn_owner_role_conversation_and_full_run(self):
        from agent.conversations import ConversationStore
        with TemporaryDirectory() as tmp:
            store = ConversationStore(str(Path(tmp)/'tasks.sqlite3'))
            key, other = store.create(8,'student'), store.create(8,'student')
            ref = 'a'*32 + '-7-format'
            def write(n, body):
                with store._connect() as db:
                    for speaker, data in [('user', {'text':'原问题'}),('agent',body)]:
                        db.execute('INSERT INTO agent_messages VALUES(?,?,?,?,?)',(key,str(n),speaker,json.dumps(data),n))
            write(1, dict(report_run=ref,routed_by='single_report_read',success=True,read_only_reference=True,answer='旧版摘要'))
            self.assertEqual(store.last_format_page(8,'student',key,ref)['answer'],'旧版摘要')
            for args in ((9,'student',key,ref),(8,'secretary',key,ref),(8,'student',other,ref),(8,'student',key,ref.replace('-7','-8'))):
                self.assertIsNone(store.last_format_page(*args))
            write(2, dict(routed_by='knowledge_paper_read', answer='另一份资料'))
            self.assertIsNone(store.last_format_page(8,'student',key,ref))

    def test_scope_validation(self):
        for kind in ('terms','numeric','format','structure'):
            raw = dict(area='论文检测',phase='解读本轮报告',report_run='b'*32+'-19-'+kind)
            self.assertEqual(workspace_snapshot(raw)['report_run'],raw['report_run'])
            self.assertNotIn('report_run',workspace_snapshot(dict(raw,area='知识库')))
            self.assertNotIn('report_run',workspace_snapshot(dict(raw,report_run='19')))
