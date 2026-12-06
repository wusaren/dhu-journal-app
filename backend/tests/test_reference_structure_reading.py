from contextlib import contextmanager
import json
import sqlite3
import unittest

from agent.writing_advice_core import _apply_link_selection, _directory_draft, _evidence_options, _uncited_outline
from agent.writing_advice_contract import BODY_SOURCE_SCOPE, EvidenceBasisError
from agent.writing_outline_work import explicit_work_plan
from services.reference_reading import read_one
from services.reference_structure import store_structure, structure_fit
from services.writing_requirements import empty_fields
from tests.test_writing_advice import fake_model


class Store:
    def __init__(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
            CREATE TABLE reference_chunks(document_id, ordinal, section, text, citation_id);
            CREATE TABLE reference_pdf_sources(document_id,sha256);
            CREATE TABLE reference_structure_v1(document_id,sha256,outline_json,reading_json DEFAULT '[]',read_state DEFAULT 'pending',
                PRIMARY KEY(document_id,sha256));
            INSERT INTO reference_pdf_sources VALUES('doc','v1');''')
        for i,text in enumerate(('系统设计', '算法实验')):
            self.db.execute('INSERT INTO reference_chunks VALUES(?,?,?,?,?)',
                ('doc',i+1,f'{i+1} {text} · 第{i+2}页',f'{i+1} {text}\n本章组织方式。'+text*290,'K%d'%i))
        store_structure(self.db,'doc','v1')

    @contextmanager
    def connect(self):
        with self.db:
            yield self.db


class ReadingTests(unittest.TestCase):
    def test_resume_from_verified_batches_never_publishes_partial_or_stale_read(self):
        store=Store()
        self.addCleanup(store.db.close)
        def read(packet):
            return {'observations':[{'id':packet[0]['id'],'quote':'本章组织方式','role':'system'}]}
        self.assertEqual(read_one(store,'doc','v1',read,1),('pending',1))
        self.assertEqual(store.db.execute('SELECT reading_json FROM reference_structure_v1').fetchone()[0],'[]')
        with self.assertRaises(ValueError):
            read_one(store,'doc','v1',lambda _: {'observations':[{'id':'invalid','role':'system','quote':'本章组织方式'}]})
        self.assertEqual(read_one(store,'doc','v1',read,1),('ready',1))
        self.assertEqual(read_one(store,'doc','v1',None),('ready',0))
        self.assertEqual(len(json.loads(store.db.execute('SELECT reading_json FROM reference_structure_v1').fetchone()[0])),2)
        with self.assertRaises(ValueError):
            read_one(store,'doc','other',read)
        self.assertGreater(structure_fit(store,[{'resource_id':'doc','sha256':'v1'}],{'outcome_type':'hybrid'})['doc'],0)

    def test_unknown_progress_is_not_a_work_declaration(self):
        self.assertIsNone(explicit_work_plan('面向服务器运维指标，采用时间序列预测并展示异常时段。'))
        self.assertIsNotNone(explicit_work_plan('已完成系统部署，未开展模型训练。'))

    def test_link_only_repair_preserves_three_levels_and_requires_an_existing_excerpt(self):
        src=dict(citation_id='K'+'0'*12,resource_id='ref',sha256='a'*64,title='人工参考',source='人工',
                 version='v1',scope=BODY_SOURCE_SCOPE+'人工',section='第二章 系统实现',excerpt='本章先描述系统任务，再展示各模块关系。',
                 content_kind='paper_reference',version_status='reference',excerpt_truncated=False)
        payload={'fields':dict(empty_fields(),title='运维指标异常检测'),'sources':[src],'outline_depth':3,'require_paper_evidence':True}
        raw=fake_model(payload)['advice']
        raw['evidence']=[]
        raw['outline'][0]['evidence_ids']=['E99']
        draft=_uncited_outline(json.dumps(raw),payload)
        self.assertIsNotNone(draft)
        options=_evidence_options([src])
        choice=dict(chapter=2,evidence_id='E1',reason='先呈现任务，再展开模块。')
        for bad in ({**choice,'chapter':4},{**choice,'evidence_id':'E99'},{}):
            with self.assertRaises(EvidenceBasisError):
                _apply_link_selection(json.dumps(bad),draft,payload,options)
        finished=_apply_link_selection(json.dumps(choice),draft,payload,options)
        self.assertEqual(finished['outline'][1]['children'],raw['outline'][1]['children'])
        self.assertEqual(finished['outline'][1]['evidence_ids'],['E1'])
        self.assertEqual(finished['evidence'][0]['quote'],src['excerpt'])
        compact=dict(chapters=[[ch['title'],ch['points'][0],[['任务分解','资料组织']]] for ch in raw['outline']],
                     references=[choice],suggestions=[],questions=[])
        built=_directory_draft(compact,payload)
        self.assertEqual(_apply_link_selection(json.dumps(choice),built,payload,options)['outline'][1]['children'],
                         [{'title':'任务分解','children':[{'title':'资料组织'}]}])
