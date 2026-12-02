import unittest

from services.paper_section_recommendations import recommend_sections


class PaperSectionRecommendationTests(unittest.TestCase):
    def test_ranking_prefers_body_evidence_and_does_not_fill_with_unrelated_headings(self):
        rows = [
            ('background', '1.1 库房货架定位', '本节说明档案借阅出入登记，不介绍计算过程或摄像头定位方法。'),
            ('method', '3.1 摄像头标定方法', '货架定位先采集摄像头图像，并将货架编号与图像坐标转换结果一一对应。'),
            ('implementation', '4.1 货架定位系统设计', ''),
            ('evaluation', '5.1 库房湿度测试', '在封闭库房中测量空气湿度，每隔十分钟记录一组样本并取中位数。'),
        ]
        sections = [{'kind': kind, 'title': title, 'citation_id': f'K{i:012x}', 'location': f'第{i}页第1行'}
                    for i, (kind, title, _) in enumerate(rows, 1)]
        chunks = [{'citation_id': section['citation_id'], 'text': title + '\n' + body}
                  for section, (_, title, body) in zip(sections, rows)]
        self.assertEqual(recommend_sections(sections, chunks, 'algorithm', '货架定位摄像头标定')[0],
                         {'citation_id': sections[1]['citation_id'], 'basis': 'topic'})
        self.assertEqual(recommend_sections(sections, chunks, 'algorithm', '唐代佛寺壁画风格'), [])

    def test_explicit_workflow_focus_prefers_an_actual_sequence(self):
        title = '图书预约系统设计'
        query = '图书预约系统的处理流程与数据流'
        specs = [
            ('4.1 ' + title, '图书预约系统的数据流图只列出登录模块、返回结果模块和表格，不说明办理步骤。'),
            ('4.2 ' + title, '图书预约系统的数据流从提交预约表单开始，经过服务端校验，最后向申请者返回处理结果。'),
        ]
        sections = [{'kind': 'implementation', 'title': heading, 'citation_id': f'K{i:012x}', 'location': f'第{i}页第1行'}
                    for i, (heading, _) in enumerate(specs, 1)]
        chunks = [{'citation_id': section['citation_id'], 'text': heading + '\n' + body}
                  for section, (heading, body) in zip(sections, specs)]
        self.assertEqual(recommend_sections(sections, chunks, 'application', query)[0],
                         {'citation_id': sections[1]['citation_id'], 'basis': 'workflow'})
