import unittest
from unittest.mock import patch

from services.writing_advice_history import _is_reviewed_reference
from services.writing_automatic_references import _shared_topic_only, select_automatic_references
from services.writing_work_sections import completed_roles, match_work_sections
from services.writing_requirements import empty_fields


def fixture_detail():
    rows = [
        ('3.2 模型训练', '我们按时间切分样本，在训练过程中记录了训练集误差，并在独立样本上验证模型。'),
        ('4.1 对比实验', '对比实验选取两种基线模型，采用相同条件汇总预测表现，并在下文讨论两者差异。'),
        ('4.2 消融实验', '在消融实验中依次去掉一个模块，保持其他条件不变，逐一记录各组结果。'),
        ('5.2 系统模块实现', '我们按告警平台的功能模块组织本节，说明采集服务、处理服务与消息推送之间的关系。'),
        ('5.4 系统测试', '在部署完成后进行了端到端测试，通过多种故障场景检验各项功能是否协同工作。'),
        ('6.1 消融实验', ''), ('7.1 模型训练', '未来计划做模型训练，还没有开展相关工作，没有可以报告的结果。'),
    ]
    heads, chunks = [], []
    for i, (title, body) in enumerate(rows):
        loc = f'第{i + 5}页第1行'
        heads.append(dict(title=title, location=loc))
        chunks.append(dict(citation_id=f'R{i}', section=f'{title} · {loc}', text=f'{title}\n{body}'))
    return dict(headings=heads, chunks=chunks)


class WorkSectionTests(unittest.TestCase):
    def test_inactive_tasks_and_equivalent_phrasings(self):
        for s in ('已完成系统实现、部署测试，未训练新模型。', '没有进行模型训练和消融实验，但已搭建告警平台并完成功能测试。',
                  '模型训练还没做。已完成告警平台的开发与部署。'):
            self.assertEqual(set(completed_roles(s)), {'系统实现', '部署与测试'})
        for s in ('', '计划训练模型并做消融实验。', '模型训练和对比实验尚未开始。'):
            self.assertEqual(completed_roles(s), [])

    def test_one_paper_different_chapters_and_source_locations(self):
        detail = fixture_detail()
        for work, outcome, expected in [
            ('模型训练、基线对比、消融实验', 'algorithm', {'R0','R1','R2'}),
            ('告警平台的开发与部署测试，未训练新模型', 'application', {'R3','R4'}),
        ]:
            rows = match_work_sections(detail, completed_roles(work), outcome)
            self.assertEqual({r['citation_id'] for r in rows}, expected)
            for r in rows:
                chunk = next(c for c in detail['chunks'] if c['citation_id'] == r['citation_id'])
                self.assertEqual(chunk['section'], f"{r['title']} · {r['location']}")
        truncated = {k: v[-2:] for k, v in detail.items()}
        self.assertEqual(match_work_sections(truncated, ['模型训练','消融实验'], 'algorithm'), [])

    def test_repeated_alias_is_not_independent_evidence(self):
        terms = {'运维指标异常检测':['运维指标','异常检测'], '时序预测与异常检测':['时间序列','异常检测']}
        checks = [dict(condition=c, matched_term='异常检测') for c in terms]
        self.assertTrue(_shared_topic_only(checks, terms))
        checks[1]['matched_term'] = '时间序列'
        self.assertFalse(_shared_topic_only(checks, terms))

    def test_ranking_no_padding_and_compatible_snapshots(self):
        f = dict(empty_fields(), title='知识图谱', completed_work='模型训练和消融实验')
        cond = dict(text='知识图谱', source='title', kind='object',mode='required',terms=['知识图谱'])
        section = dict(aspect='模型训练', title='训练步骤', location='第6页第1行', citation_id='R1')
        checks = [dict(condition='知识图谱',matched_term='知识图谱',status='supported',mode='required')]
        def hit(token, sections, state='direct'):
            return dict(status=state, advice_token=token, checks=checks, work_sections=sections)
        rows = [hit('empty',[]), hit('weaker',[section]), hit('stronger',[section,{**section,'aspect':'消融实验'}])]
        with patch('services.writing_automatic_references.automatic_conditions', return_value=[cond]), patch(
                'services.writing_automatic_references.find_evidence', return_value={'candidates':rows}):
            self.assertEqual(select_automatic_references(1, 'owner', f), ('direct',['stronger','weaker']))
            rows[:] = rows[:1]
            self.assertEqual(select_automatic_references(1, 'owner', f), ('no_match',[]))
        ref = dict(resource_id='local',title='知识图谱',sha256='a'*64,status='direct',reason='linked_required',checks=checks)
        self.assertTrue(_is_reviewed_reference(ref))
        self.assertTrue(_is_reviewed_reference(dict(ref, work_sections=[section])))
        self.assertFalse(_is_reviewed_reference(dict(ref, work_sections=[dict(section, text='不应保存的正文')])))
