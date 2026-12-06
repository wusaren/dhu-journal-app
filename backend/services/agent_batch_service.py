"""Owner-scoped access and immutable report exports for existing batches."""

from datetime import datetime, timezone, timedelta
import hashlib
from io import BytesIO
import json
from pathlib import Path
import re

from flask import current_app
from models import BatchJob, PaperCheckResult
from agent.batch_analysis import analyze_batch, module_checks

BACKEND = Path(__file__).resolve().parents[1]


def owned_batch(owner_id, batch_id, *, for_update=False):
    if type(batch_id) is not int or batch_id < 1:
        raise ValueError('请选择有效的批次编号。')
    query = BatchJob.query.filter_by(id=batch_id, operator_id=int(owner_id)).populate_existing()
    batch = (query.with_for_update() if for_update else query).first()
    if batch is None:
        raise PermissionError('批次不存在或不属于当前账号。')
    return batch


def list_batches(owner_id, limit=20):
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError('每页批次数必须为 1 至 50。')
    records = BatchJob.query.filter_by(operator_id=int(owner_id)).order_by(BatchJob.created_at.desc(), BatchJob.id.desc()).limit(limit + 1).all()
    return {'success': True, 'data': {'batches': [{'batch_id': b.id, 'status': b.status,
            'declared_total': b.total_papers, 'created_at': b.created_at.isoformat() if b.created_at else None}
            for b in records[:limit]], 'has_more': len(records) > limit,
            'scope': '仅当前账号创建的批次；列表不代表已经选择某个批次。'}}


def _root():
    return Path(current_app.config.get('BATCH_ARTIFACT_ROOT', BACKEND / 'uploads' / 'batch_check')).resolve()


def _safe_artifact(path, batch, original=False):
    if not path or not batch.output_path:
        return None
    folder = Path(batch.output_path).resolve()
    candidate = Path(path).resolve()
    boundary = _root() if original else folder
    if not folder.is_relative_to(_root()) or not candidate.is_relative_to(boundary) or not candidate.is_file():
        return None
    return candidate


def _saved_modules(paper, batch):
    raw = paper.details_json
    if isinstance(raw, dict):
        data = raw.get('data', raw)
        if isinstance(data, dict):
            modules = data.get('results', data)
            if isinstance(modules, dict) and any(isinstance(v, dict) and 'checks' in v for v in modules.values()):
                return modules
    suffix = '_检查报告.txt'
    if paper.report_path and str(paper.report_path).endswith(suffix):
        path = _safe_artifact(str(paper.report_path)[:-len(suffix)] + '_result.json', batch)
        if path and path.stat().st_size <= 20 * 1024 * 1024:
            try:
                data = json.loads(path.read_text(encoding='utf-8-sig'))
                if isinstance(data, dict):
                    data = data.get('data', data)
                    result = data.get('results', data) if isinstance(data, dict) else None
                    if isinstance(result, dict):
                        return result
            except (OSError, ValueError):
                pass
    return {}


def explain_saved_batch(owner_id, batch_id, question):
    from agent.batch_result_reader import render
    batch = owned_batch(owner_id, batch_id)
    papers = PaperCheckResult.query.filter_by(batch_job_id=batch.id).order_by(PaperCheckResult.id).limit(501).all()
    if len(papers) > 500:
        raise ValueError('此批次超过一次可解读的 500 篇，请查看批次明细。')
    return render(batch, papers, question, lambda paper: _saved_modules(paper, batch))


def _paper_rows(batch):
    papers = PaperCheckResult.query.filter_by(batch_job_id=batch.id).order_by(PaperCheckResult.id).limit(501).all()
    if len(papers) > 500:
        raise ValueError('首版报告每批最多读取500篇，请先拆分批次；不会返回截断的全批次统计。')
    rows = []
    for p in papers:
        checks = module_checks(_saved_modules(p, batch))
        rows.append({'paper_id': p.id, 'filename': p.original_filename or '', 'check_status': p.check_status,
                     'pass_rate': p.pass_rate, 'module_checks': checks,
                     'original_available': bool(_safe_artifact(p.original_path, batch, original=True)),
                     'report_available': bool(_safe_artifact(p.report_path, batch)),
                     'annotated_available': bool(_safe_artifact(p.annotated_path, batch))})
    return rows


def get_analysis(owner_id, batch_id):
    batch = owned_batch(owner_id, batch_id)
    data = analyze_batch({'batch_id': batch.id, 'status': batch.status, 'declared_total': batch.total_papers,
                          'pass_threshold': batch.pass_threshold,
                          'created_at': batch.created_at.isoformat() if batch.created_at else None}, _paper_rows(batch))
    raw = json.dumps({'report_schema_version': 1, 'analysis': data}, ensure_ascii=False, sort_keys=True, allow_nan=False).encode('utf-8')
    data['snapshot_sha256'] = hashlib.sha256(raw).hexdigest()
    data['source']['snapshot_sha256'] = data['snapshot_sha256']
    for row in data['papers']:
        row['actions'] = [{'label': label, 'url': f'/api/agent/batches/{batch_id}/papers/{row["paper_id"]}/{kind}'}
                          for kind, label, present in [('original', '原始论文', row['original_available']),
                                                       ('report', '检测报告', row['report_available']),
                                                       ('annotated', '批注文档', row['annotated_available'])] if present]
    return {'success': True, 'data': data}


def paper_artifact(owner_id, batch_id, paper_id, kind):
    batch = owned_batch(owner_id, batch_id)
    if type(paper_id) is not int or kind not in {'original', 'report', 'annotated'}:
        raise ValueError('文件参数不正确。')
    paper = PaperCheckResult.query.filter_by(id=paper_id, batch_job_id=batch_id).first()
    path = _safe_artifact(getattr(paper, kind + '_path', None), batch, original=kind == 'original') if paper else None
    if path is None:
        raise FileNotFoundError('该文件不存在或不在批次输出目录中。')
    return path


def _report_root(owner_id, batch_id, token):
    if not re.fullmatch(r'[a-f0-9]{64}', token):
        raise ValueError('报告引用不正确。')
    root = Path(current_app.config.get('AGENT_BATCH_REPORT_FOLDER', BACKEND / 'uploads' / 'agent_batch_reports')).resolve()
    return root / str(int(owner_id)) / str(int(batch_id)) / token


def _document(data):
    from docx import Document
    from docx.shared import Inches, Pt, RGBColor
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    document = Document()
    section = document.sections[0]
    section.page_width, section.page_height = Inches(8.5), Inches(11)
    section.top_margin = section.bottom_margin = Inches(.8)
    section.left_margin = section.right_margin = Inches(.85)
    for name in ['Normal', 'Title', 'Heading 1', 'Heading 2']:
        style = document.styles[name]
        style.font.name = 'Microsoft YaHei'
        style.font.color.rgb = RGBColor(0, 0, 0)
        style.element.rPr.rFonts.set(qn('w:eastAsia'), 'Microsoft YaHei')
    for border in list(document.styles.element.iter(qn('w:pBdr'))):
        border.getparent().remove(border)
    document.styles['Normal'].font.size = Pt(11)
    document.styles['Normal'].paragraph_format.space_after = Pt(7)
    document.styles['Title'].font.size = Pt(22)
    document.add_paragraph('批量论文格式检测分析报告', 'Title')
    document.add_paragraph(f"批次 {data['batch_id']}    状态 {data['status']}\n生成时间 {data['generated_at']}\n数据快照 {data['snapshot_sha256'][:16]}")
    document.add_paragraph('本报告依据本批次已保存的格式检测记录生成，未重新检测。统计由后端计算，格式达标按本批次阈值判断；不代表逐项全部合格或已经人工审核。')

    def table(headers, rows):
        t = document.add_table(rows=1, cols=len(headers))
        t.style = 'Table Grid'
        t.autofit = False
        widths = [1.15, 3.9, 1.75] if len(headers) == 3 else None
        for i, value in enumerate(headers):
            t.rows[0].cells[i].text = str(value)
        repeat = OxmlElement('w:tblHeader')
        t.rows[0]._tr.get_or_add_trPr().append(repeat)
        for row in rows:
            cells = t.add_row().cells
            for i, value in enumerate(row):
                cells[i].text = str(value)
        for index, row in enumerate(t.rows):
            for i, cell in enumerate(row.cells):
                if widths:
                    cell.width = Inches(widths[i])
                borders = OxmlElement('w:tcBorders')
                for side in ['top', 'left', 'bottom', 'right']:
                    edge = OxmlElement('w:' + side)
                    edge.set(qn('w:val'), 'single'); edge.set(qn('w:sz'), '4'); edge.set(qn('w:color'), 'D9D9D9')
                    borders.append(edge)
                cell._tc.get_or_add_tcPr().append(borders)
                if index == 0:
                    fill = OxmlElement('w:shd'); fill.set(qn('w:fill'), 'E8EDF0')
                    cell._tc.get_or_add_tcPr().append(fill)
                for paragraph in cell.paragraphs:
                    paragraph.paragraph_format.space_after = Pt(3)
                    paragraph.paragraph_format.space_before = Pt(3)
                    for run in paragraph.runs:
                        run.font.size = Pt(10.5)
                        run.bold = index == 0

    counts = data['counts']
    document.add_heading('检测概况', level=1)
    table(['指标', '数量'], [(label, counts[key]) for key, label in [
        ('records', '现有论文记录'), ('completed', '检测完成'), ('failed', '检测执行失败'),
        ('pending', '待处理'), ('other_status', '其他执行状态'), ('threshold_passed', '达到阈值'), ('needs_revision', '低于阈值需修改'),
        ('unknown_pass_rate', '已完成但数值缺失或无效')]])
    document.add_paragraph(f"阈值 {data['pass_threshold'] if data['pass_threshold'] is not None else '未记录'}%；平均通过率 {data['average_pass_rate'] if data['average_pass_rate'] is not None else '无法计算'}%，有效样本 {data['average_sample_count']} 篇。")
    document.add_heading('共性问题与建议', level=1)
    coverage = data['details_coverage']
    document.add_paragraph(f"结构化明细覆盖 {coverage['readable']}/{coverage['completed']} 篇已完成论文。以下按模块出现未通过检查的论文数降序排列，不推断缺失明细论文的错误。")
    for item in data['module_statistics']:
        if item['papers_with_failures']:
            document.add_paragraph(f"模块 {item['module']}：{item['papers_with_failures']}/{item['papers_with_checks']} 篇有未通过项，共 {item['failed_checks']} 个未通过检查项。建议先核对这些论文的原检测报告，再按对应模板要求修改；本报告不提供未保存的页码或原文定位。")
    if not any(m['papers_with_failures'] for m in data['module_statistics']):
        document.add_paragraph('现有可读明细未提供可汇总的失败模块；不据此认定整批没有格式问题。')
    document.add_heading('单篇概况', level=1)
    table(['论文编号', '文件名', '检测结论'], [(p['paper_id'], p['filename'], p['outcome']) for p in data['papers']])
    document.add_heading('数据来源和限制', level=1)
    for item in data['limitations']:
        document.add_paragraph(item, 'List Bullet')
    document.add_paragraph('来源：batch_jobs、paper_check_results 及安全目录内已保存的结构化结果文件。当前模板版本未与历史结果绑定。模型在聊天中的解释不改变这些统计。')
    out = BytesIO(); document.save(out)
    return out.getvalue()


def export_reports(owner_id, batch_id):
    from openpyxl import Workbook
    result = get_analysis(owner_id, batch_id)
    data = result['data']
    token = data['snapshot_sha256']
    folder = _report_root(owner_id, batch_id, token)
    folder.mkdir(parents=True, exist_ok=True)
    data['generated_at'] = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')
    paths = {'word': folder / 'analysis.docx', 'excel': folder / 'summary.xlsx'}
    if not all(path.is_file() for path in paths.values()):
        from uuid import uuid4
        contents = {'word': _document(data)}
        workbook = Workbook(); sheet = workbook.active; sheet.title = '论文检测概况'
        sheet.append(['论文编号', '文件名', '执行状态', '通过率', '阈值结论', '明细可读'])
        for paper in data['papers']:
            name = paper['filename']
            if name.startswith(('=', '+', '-', '@')):
                name = "'" + name
            sheet.append([paper['paper_id'], name, paper['check_status'], paper['pass_rate'], paper['outcome'], '是' if paper['details_available'] else '否'])
        sheet.freeze_panes = 'A2'; sheet.auto_filter.ref = sheet.dimensions
        for col, width in [('A', 14), ('B', 56), ('C', 18), ('D', 14), ('E', 24), ('F', 14)]:
            sheet.column_dimensions[col].width = width
        from openpyxl.styles import Font, PatternFill
        for cell in sheet[1]:
            cell.font = Font(bold=True); cell.fill = PatternFill('solid', fgColor='E8EDF0')
        overview = workbook.create_sheet('批次统计与口径')
        overview.append(['统计项', '值'])
        for key, value in data['counts'].items():
            overview.append([key, value])
        overview.append(['批次编号', batch_id]); overview.append(['检测阈值', data['pass_threshold']])
        overview.append(['平均通过率', data['average_pass_rate']]); overview.append(['平均值有效样本数', data['average_sample_count']])
        for limitation in data['limitations']:
            overview.append(['统计限制', limitation])
        overview.column_dimensions['A'].width = 28; overview.column_dimensions['B'].width = 90
        buffer = BytesIO(); workbook.save(buffer); contents['excel'] = buffer.getvalue()
        for kind, path in paths.items():
            temp = folder / (uuid4().hex + '.tmp')
            temp.write_bytes(contents[kind]); temp.replace(path)
    return {'success': True, 'data': {**data,
            'artifacts': [{'label': label, 'url': f'/api/agent/batches/{batch_id}/reports/{token}/{kind}'}
                          for kind, label in [('word', '批量分析报告 Word'), ('excel', '批量汇总 Excel')]],
            'source': data['source']}}


def report_artifact(owner_id, batch_id, token, kind):
    owned_batch(owner_id, batch_id)
    if kind not in {'word', 'excel'}:
        raise ValueError('报告类型不正确。')
    path = _report_root(owner_id, batch_id, token) / ('analysis.docx' if kind == 'word' else 'summary.xlsx')
    if not path.is_file():
        raise FileNotFoundError('报告尚未生成或已经移除，请在助手中重新生成。')
    return path
