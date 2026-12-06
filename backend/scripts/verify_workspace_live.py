"""Real HTTP/UI/checker/worker acceptance on artificial DOCX and isolated SQLite."""

import argparse
from io import BytesIO
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
from uuid import uuid4
from zipfile import ZipFile

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
FRONT = ROOT / 'front' / 'dhu-Journal-app'
sys.path.insert(0, str(BACKEND))


def artifacts_verified(folder):
    from lxml import etree
    from openpyxl import load_workbook
    reports = folder / 'downloads'
    namespace = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
    artifacts = []
    for path in sorted(reports.iterdir()):
        evidence = {'name': path.name, 'bytes': path.stat().st_size,
                    'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
        if path.suffix == '.docx':
            with ZipFile(path) as archive:
                comments = etree.fromstring(archive.read('word/comments.xml'))
                document = etree.fromstring(archive.read('word/document.xml'))
                attribute = '{' + namespace['w'] + '}id'
                ids = {node.get(attribute) for node in comments.findall('w:comment', namespace)}
                for tag in ('commentRangeStart', 'commentRangeEnd', 'commentReference'):
                    assert ids == {node.get(attribute) for node in document.findall('.//w:' + tag, namespace)}, tag
                assert ids, 'Annotations must contain actual anchored comments'
                evidence.update(anchored_comments=len(ids), docx_zip_valid=True)
        elif path.suffix == '.xlsx':
            book = load_workbook(path, read_only=True, data_only=True)
            sheet = book['论文审核汇总']
            students = [row for row in sheet.iter_rows(min_row=2, values_only=True) if row[1] in ('DEMO001', 'DEMO002')]
            assert len(students) == 2, 'Workbook must contain both actual worker results'
            assert all(row[4] == '已完成' for row in students), students
            labels = [row[0] for row in sheet.iter_rows(values_only=True) if isinstance(row[0], str)]
            assert '检测执行成功: 2' in labels
            assert f'审核通过: {sum(row[5] == "已通过" for row in students)}' in labels
            assert not any(label.startswith('通过:') for label in labels)
            evidence.update(worksheets=book.sheetnames, student_rows=len(students))
            book.close()
        elif path.suffix == '.txt':
            text = path.read_text(encoding='utf-8-sig')
            assert len(text) > 100, 'A report must contain detector output, not an empty download'
            assert 'SHA-256' in text
            evidence['report_text_verified'] = True
        artifacts.append(evidence)
    assert len([row for row in artifacts if row['name'].endswith('.docx')]) >= 2
    assert len([row for row in artifacts if row['name'].endswith('.txt')]) >= 2
    return artifacts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--back-port', type=int, default=5062)
    parser.add_argument('--front-port', type=int, default=5179)
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument('--writing-only', action='store_true', help='Verify private writing uploads without running detectors')
    scope.add_argument('--references-only', action='store_true', help='Verify reference browsing with artificial papers and no detectors')
    scope.add_argument('--knowledge-management-only', action='store_true', help='Verify catalog upload/removal on artificial files')
    scope.add_argument('--writing-matches-only', action='store_true', help='Verify local writing resource matching with artificial sources')
    scope.add_argument('--writing-real-matches-only', action='store_true', help='Read installed paper metadata/school clauses with isolated accounts')
    scope.add_argument('--writing-advice-only', action='store_true', help='Writing advice UI over real routes, artificial sources and an explicit model stub')
    scope.add_argument('--student-journey-only', action='store_true', help='Real writing upload -> scoped paper check -> exact history -> prepared recheck')
    scope.add_argument('--writing-links-only', action='store_true', help='Explicit saved-guidance links with real checks and artificial signed snapshots; no model calls')
    scope.add_argument('--check-recovery-only', action='store_true', help='Reload/response-loss recovery through real requests with artificial detector timing')
    scope.add_argument('--supervision-only', action='store_true', help='Advisor account lookup and read-only student history without linking, plus batch scope UI')
    scope.add_argument('--combined-checks-only', action='store_true', help='Independent student/advisor checks and a combined secretary batch on artificial DOCX')
    scope.add_argument('--batch-assistant-only', action='store_true', help='Secretary batch preview and explicit UI submission on real isolated routes')
    scope.add_argument('--batch-result-source', type=Path, help='Read the archived two-paper artificial batch in an isolated copy, without running detectors')
    scope.add_argument('--single-report-paper', type=Path, help='Two real local checks on one Word document; discuss the first saved reports offline')
    scope.add_argument('--knowledge-paper-discussion', action='store_true', help='Ask about two existing reference papers using a local copy of the installed index')
    scope.add_argument('--numeric-only', action='store_true', help='Combined and numeric-only degree workspace checks using artificial Word documents')
    args = parser.parse_args()
    prefix = 'supervision_live' if args.supervision_only else 'check_recovery_live' if args.check_recovery_only else 'writing_links_live' if args.writing_links_only else 'student_journey_live' if args.student_journey_only else 'writing_advice_live' if args.writing_advice_only else 'writing_real_matches_live' if args.writing_real_matches_only else 'writing_matches_live' if args.writing_matches_only else 'knowledge_management_live' if args.knowledge_management_only else 'references_live' if args.references_only else 'writing_live' if args.writing_only else 'workspace_live'
    if args.combined_checks_only:
        prefix = 'combined_checks_live'
    if args.batch_assistant_only:
        prefix = 'batch_assistant_live'
        os.environ['AGENT_CORE_URL'] = 'http://127.0.0.1:1'
    if args.numeric_only:
        prefix = 'numeric_workspace_live'
    if args.knowledge_paper_discussion:
        prefix = 'knowledge_paper_discussion'
        os.environ['AGENT_CORE_URL'] = 'http://127.0.0.1:1'
    if args.single_report_paper:
        prefix = 'single_report_live'
        args.single_report_paper = args.single_report_paper.resolve(strict=True)
        assert args.single_report_paper.suffix.lower() == '.docx'
        input_hash = hashlib.sha256(args.single_report_paper.read_bytes()).digest()
        os.environ['AGENT_CORE_URL'] = 'http://127.0.0.1:1'
    if args.batch_result_source:
        prefix = 'saved_batch_result_live'
        args.batch_result_source = args.batch_result_source.resolve(strict=True)
        os.environ['AGENT_CORE_URL'] = 'http://127.0.0.1:1'
    output = BACKEND / 'temp' / (prefix + ('_20261116_' if args.supervision_only else '_20261115_') + uuid4().hex[:8])
    output.mkdir(parents=True)
    for port in (args.back_port, args.front_port):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', port))
    for key in ('DASHSCOPE_API_KEY', 'BAILIAN_API_KEY', 'API_KEY', 'OPENAI_API_KEY'):
        os.environ.pop(key, None)
    os.environ.update(API_BASE='http://127.0.0.1:1', HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
                      NO_PROXY='127.0.0.1,localhost')
    from serve_knowledge_capture import local_connections_only
    local_connections_only()
    from prepare_format_demo import create
    samples = output / 'samples'; samples.mkdir()
    for index, filename in enumerate(('DEMO001_人工作者甲_图书预约.docx', 'DEMO002_人工作者乙_教室预约.docx'), 1):
        if not args.batch_result_source and not args.single_report_paper and not args.knowledge_paper_discussion:
            create(samples / filename, index)
    before = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in samples.iterdir()}

    from serve_agent_acceptance import create_app
    app = create_app(output, f'http://127.0.0.1:{args.front_port}')
    from flask import jsonify, request
    from blueprints.paper_checks import paper_checks_bp
    from blueprints.operator import operator_bp
    from blueprints.writing_requirements import writing_requirements_bp
    app.register_blueprint(paper_checks_bp); app.register_blueprint(operator_bp)
    app.register_blueprint(writing_requirements_bp)
    app.config.update(SESSION_COOKIE_NAME='workspace_live_' + output.name[-8:],
        BATCH_ARTIFACT_ROOT=str(output / 'batches'), FORMAT_CHECK_CONTENT_FOLDER=str(output / 'content_details'),
        WRITING_DRAFT_DB=str(output / 'private_drafts.sqlite3'), WRITING_ATTACHMENT_FOLDER=str(output / 'private_attachments'))
    source_fingerprints = {}
    if args.knowledge_paper_discussion:
        import sqlite3
        from contextlib import closing
        from services.knowledge_papers import DEFAULT_ROOT
        source = BACKEND / 'instance/paper_references.sqlite3'
        target = output / 'paper_references.sqlite3'
        with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as src, closing(sqlite3.connect(target)) as dst:
            src.backup(dst)
        app.config.update(KNOWLEDGE_PAPER_DIR=str(DEFAULT_ROOT), PAPER_REFERENCE_DB=str(target))
    if args.writing_real_matches_only:
        from agent.knowledge_search import DEFAULT_ROOT as SCHOOL_ROOT
        from services.knowledge_papers import DEFAULT_ROOT as PAPER_ROOT
        for path in (SCHOOL_ROOT / 'index.sqlite3', PAPER_ROOT / 'resources.json'):
            if not path.is_file():
                raise RuntimeError('Installed real catalog/index required: ' + path.name)
            source_fingerprints[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
        app.config.update(AGENT_KNOWLEDGE_DIR=str(SCHOOL_ROOT), KNOWLEDGE_PAPER_DIR=str(PAPER_ROOT))
    if not (args.writing_only or args.references_only or args.knowledge_management_only or args.writing_matches_only or args.writing_real_matches_only or args.writing_advice_only or args.student_journey_only or args.writing_links_only or args.check_recovery_only):
        from flask_security import hash_password
        from models import Role, User, db
        with app.app_context():
            role = Role(name='supervisor') if args.supervision_only or args.numeric_only else Role.query.filter_by(name='student').one()
            db.session.add(User(username='acceptance_supervisor', password=hash_password('acceptance-only-password'),
                email='supervisor@acceptance.invalid', fs_uniquifier=uuid4().hex, active=True,
                roles=[role]))
            db.session.commit()
    if args.numeric_only:
        from docx import Document
        from tests.test_numeric_document import paper_docx
        from tests.test_paper_structure_check import add_toc
        chinese = Document(BytesIO(paper_docx()))
        results_heading = next(paragraph for paragraph in chinese.paragraphs if paragraph.text == '3 结果与讨论')
        results_heading.insert_paragraph_before('系统架构按前端页面、后端服务和审核模块划分，数据库表记录图书预约任务，审批结果可以按状态检索。')
        results_heading.insert_paragraph_before('接口调用顺序按请求体和响应数据流说明，部署环境为调度与存储分别配置服务；前端负责显示任务处理状态。')
        add_toc(chinese, [(1, '1 引言'), (1, '2 材料与方法'), (1, '3 旧结果与讨论'), (1, '4 结论'), (1, '摘要')])
        chinese.save(output / 'numeric-chinese.docx')
        english = Document()
        english.add_heading('Benchmark of an artificial scheduling service', 0)
        for title, text in (('Abstract', 'The response latency was 120 ms.'), ('Methods', 'We used an artificial service.'),
                            ('Results', 'The response latency was 155 ms.'), ('Conclusion', 'This is an artificial acceptance paper.')):
            english.add_heading(title, 1); english.add_paragraph(text)
        english.save(output / 'numeric-english.docx')
    if args.writing_only or args.student_journey_only:
        from docx import Document
        from reportlab.pdfgen.canvas import Canvas
        writing_samples = output / 'writing-samples'; writing_samples.mkdir()
        document = Document(); document.add_paragraph('人工研究需求：图书预约系统')
        table = document.add_table(rows=1, cols=2)
        table.cell(0, 0).text = '章节组织'; table.cell(0, 1).text = '研究背景、设计与验证'
        document.add_paragraph('参考文献应与研究问题相关。')
        document.save(writing_samples / 'writing.docx')
        canvas = Canvas(str(writing_samples / 'writing.pdf'))
        canvas.drawString(50, 750, 'Artificial PDF writing requirements'); canvas.showPage(); canvas.save()
    if args.references_only or args.writing_matches_only or args.writing_advice_only:
        from werkzeug.datastructures import FileStorage
        from services.knowledge_papers import install_paper_resources
        from services.knowledge_catalog import KnowledgeCatalog
        from models import User
        sources = output / 'reference-samples'; sources.mkdir()
        entries = []
        for index in range(1, 7):
            filename = f'artificial-{index}.caj'
            (sources / filename).write_bytes(b'KDH 2.00 Artificial reference catalog acceptance ' + str(index).encode('ascii'))
            title = f'人工视觉分割论文{index}：多模态方法研究' if args.writing_matches_only or args.writing_advice_only else f'人工参考论文{index}：论文写作结构与方法研究'
            entries.append(dict(id=f'dhu-master-2025-acceptance-{index}', filename=filename,
                title=title, author=f'人工作者{index}', discipline='计算机技术'))
        if args.writing_advice_only:
            from reportlab.pdfgen.canvas import Canvas
            from services.paper_reference_index import PaperReferenceIndex
            reference_title = 'Artificial Library Reservation Reference'
            reference_id = 'dhu-master-2025-automatic-acceptance'
            (sources / 'automatic.caj').write_bytes(b'KDH 2.00 Artificial automatic reference fixture')
            entries.append(dict(id=reference_id, filename='automatic.caj', title=reference_title,
                                author='Artificial Author', discipline='Library Science'))
            pdf = sources / 'automatic.pdf'
            canvas = Canvas(str(pdf))
            canvas.drawString(20, 700, reference_title)
            canvas.drawString(20, 680, 'Artificial Author')
            for _ in range(3):
                canvas.showPage()
            canvas.drawString(20, 700, '4.1 Experimental validation')
            canvas.drawString(20, 680, 'Lantern cataloguing uses shelf grouping in the artificial library.')
            canvas.drawString(20, 660, 'Artificial reservation validation uses repeated trials.')
            canvas.save()
        install_paper_resources(output / 'paper_sources', sources, entries)
        with app.app_context():
            if args.writing_advice_only:
                PaperReferenceIndex().attach_archive_pdf(reference_id, pdf)
            secretary = User.query.filter_by(username='acceptance_secretary').one()
            catalog = KnowledgeCatalog()
            for shared, suffix, title in (('true', '.txt', '人工文本论文：图书预约系统'), ('false', '.md', '人工私有论文：不应展示')):
                catalog.upload(secretary.id, dict(category='templates', kind='excellent_paper', title=title,
                    source='人工验收资料', shared=shared),
                    FileStorage(BytesIO('人工论文正文：研究背景、设计与验证。\n仅用于本地验收。'.encode('utf-8')), filename='artificial' + suffix))
            if args.writing_matches_only:
                catalog.upload(secretary.id, dict(category='standards', kind='writing_standard', title='视觉分割私有规范',
                    source='人工私有资料', shared='false'), FileStorage(BytesIO(b'Private artificial source'), filename='private.txt'))
        if args.writing_matches_only or args.writing_advice_only:
            from agent.knowledge_search import install_documents
            documents = []
            for key, kind, text in (('school-template', 'school_template', '中文摘要通常为300至600字，博士论文字数为8至10万字。'),
                                    ('school-requirements', 'writing_standard', '中文摘要应简明完整，博士论文字数一般不少于6万字。')):
                raw = text.encode('utf-8')
                documents.append({'metadata': dict(id=key, title='人工研究生资料-' + key, source='人工验收学校资料',
                    category='templates' if kind == 'school_template' else 'standards', kind=kind,
                    kind_name='学校论文模板' if kind == 'school_template' else '论文写作规范', version='人工测试版',
                    description='人工规范目录', scope='研究生资料', filename=key + '.txt', size=len(raw),
                    sha256=hashlib.sha256(raw).hexdigest(), created_at='2026-11-15T00:00:00Z'),
                    'asset': raw, 'blocks': [dict(section='中文摘要与篇幅', text=text, content_kind='requirement')]})
            install_documents(output / 'school_sources', documents)
    advice_calls = []
    if args.writing_advice_only:
        import services.writing_advice as guidance
        from tests.test_writing_advice import fake_model
        def artificial_model(payload):
            if payload['fields']['title'] == 'Lantern cataloguing':
                assert payload.get('require_paper_evidence') and payload['sources'][0]['content_kind'] == 'paper_reference'
            advice_calls.append({'sources': len(payload['sources']), 'fields': payload['fields']})
            if '失败模拟' in payload['fields']['title']:
                raise guidance.AdviceProblem(503, 'core_unavailable', '人工模型替身：服务暂不可用')
            result = fake_model(payload)
            if '无引用模拟' in payload['fields']['title']:
                result['advice']['evidence'] = []
                for row in result['advice']['suggestions']:
                    row['citation_ids'] = []
                    row['evidence_ids'] = []
                    row['text'] = '明确研究目标与验证范围。'
            return result
        guidance.call_writing_core = artificial_model
    if args.writing_links_only:
        from models import User
        from services.writing_advice_history import WritingAdviceHistory, issue_save_receipt
        from services.writing_requirements import empty_fields
        from tests.test_writing_advice import fake_model
        with app.app_context():
            owner = User.query.filter_by(username='acceptance_student').one()
            fixtures = []
            for width in (1440, 1100, 390, 320):
                fields = {**empty_fields(), 'title': '人工来源主题' + str(width), 'discipline': '计算机技术',
                          'direction': '预约系统', 'requirements': '保存时的需求：仅参考章节组织，不改变格式检测规则。'}
                result = {'advice': fake_model({'sources': []})['advice'], 'sources': [],
                          'generated_at': '2026-11-15T00:00:00+00:00', 'model_used': True,
                          'executed_by': 'jiuwen_writing_advice', 'detector_linked': False,
                          'requirements_saved': False, 'attachment_included': False}
                token = issue_save_receipt(owner.fs_uniquifier, uuid4().hex, fields, result)
                fixtures.append({'width': width, 'advice': WritingAdviceHistory().save(owner.fs_uniquifier, token)[0]})
            (output / 'writing_link_fixtures.json').write_text(json.dumps(fixtures, ensure_ascii=False, indent=2), encoding='utf-8')
    recovery_calls = []
    if args.check_recovery_only:
        import blueprints.paper_checks as checks
        real_check = checks.run_format_check
        def timed_check(record, profile, modules):
            delay = 8 if len(recovery_calls) % 2 else 0
            recovery_calls.append({'file_id': record.id, 'modules': list(modules), 'artificial_delay_seconds': delay})
            if delay:
                time.sleep(delay)
            return real_check(record, profile, modules=modules)
        checks.run_format_check = timed_check
    if args.batch_result_source:
        import sqlite3
        from contextlib import closing
        source = args.batch_result_source
        assert source.parent.name.startswith('batch_assistant_live_') and source.name == 'acceptance.sqlite3'
        source_hash = hashlib.sha256(source.read_bytes()).digest()
        with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as src, closing(sqlite3.connect(output / 'acceptance.sqlite3')) as dst:
            assert src.execute('select count(*) from batch_jobs').fetchone() == (1,)
            assert src.execute('select original_filename from paper_check_results order by id').fetchall() == [
                ('DEMO001_人工作者甲_图书预约.docx',), ('DEMO002_人工作者乙_教室预约.docx',)]
            for table in ('batch_jobs', 'paper_check_results'):
                data = src.execute('SELECT * FROM ' + table).fetchall()
                dst.executemany('INSERT INTO ' + table + ' VALUES (' + ','.join('?' for _ in data[0]) + ')', data)
            dst.execute("UPDATE batch_jobs SET operator_id=(SELECT id FROM users WHERE username='acceptance_secretary')")
            dst.commit()
        def saved_rows():
            with closing(sqlite3.connect((output / 'acceptance.sqlite3').as_uri() + '?mode=ro', uri=True)) as connection:
                return [connection.execute('SELECT * FROM ' + table + ' ORDER BY id').fetchall() for table in ('batch_jobs', 'paper_check_results')]
        initial_saved = saved_rows()
        blocked_starts = []
    os.chdir(output)
    logging.basicConfig(level=logging.WARNING)
    logging.getLogger('werkzeug').setLevel(logging.ERROR)
    def tool_snapshot():
        from agent.task_store import AgentTaskStore
        with AgentTaskStore()._connect() as conn:
            return [tuple(r) for r in conn.execute('SELECT * FROM agent_tool_runs ORDER BY task_id, action')]
    before_discussion = []
    @app.before_request
    def prohibit_unrelated_work():
        if request.path == '/api/agent/chat':
            workspace = json.loads(request.form.get('page_context', '{}')).get('workspace', {})
            if args.knowledge_paper_discussion and workspace.get('knowledge_paper'):
                pass
            elif args.single_report_paper and workspace.get('report_run'):
                if not before_discussion:
                    before_discussion.extend(tool_snapshot())
            elif not (args.batch_assistant_only or args.batch_result_source) or workspace.get('area') != '批量检测':
                return jsonify(success=False, message='Model conversations are outside this acceptance run.'), 409
        if args.knowledge_paper_discussion and request.method not in ('GET','HEAD','OPTIONS') and request.path.startswith(('/api/knowledge','/api/paper-references','/api/paper-checks','/api/operator')):
            return jsonify(success=False, message='No detector or knowledge modifications allowed'), 409
        if args.batch_result_source and request.path.startswith('/api/operator/') and request.method not in ('GET','HEAD','OPTIONS'):
            blocked_starts.append(request.path)
            return jsonify(success=False, message='This acceptance may only read the saved batch.'), 409
        if request.path == '/api/writing-requirements/advice/generate' and not args.writing_advice_only:
            return jsonify(success=False, message='Model generation is outside this acceptance run.'), 409
        if args.writing_real_matches_only and request.method not in {'GET', 'HEAD', 'OPTIONS'} and request.path not in {'/api/login', '/api/writing-requirements/matches'}:
            return jsonify(success=False, message='This read-only source acceptance does not allow mutations.'), 409
    @app.get('/acceptance/workspace-health')
    def workspace_health():
        return jsonify(mode='isolated_real_workspace', nonce=output.name, paid_models=False)

    from models import BatchJob, FormatCheckFile, db
    with app.app_context():
        assert db.engine.url.drivername == 'sqlite'
        assert Path(db.engine.url.database).resolve().is_relative_to(output)
    from werkzeug.serving import make_server
    server = make_server('127.0.0.1', args.back_port, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    env = os.environ.copy()
    env.update(WORKSPACE_LIVE_FRONT_PORT=str(args.front_port), WORKSPACE_LIVE_BACK_PORT=str(args.back_port),
               WORKSPACE_LIVE_OUTPUT=str(output), WORKSPACE_LIVE_BASE=f'http://127.0.0.1:{args.front_port}')
    node = shutil.which('node')
    if not node:
        server.shutdown(); raise RuntimeError('Node.js is required for UI acceptance')
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
    frontend = None
    try:
        with (output / 'frontend.log').open('w', encoding='utf-8') as front_log:
            frontend = subprocess.Popen([node, str(FRONT / 'scripts/serve_workspace_live.cjs')], cwd=FRONT,
                env=env, stdout=front_log, stderr=subprocess.STDOUT, creationflags=flags)
            import urllib.request
            for _ in range(90):
                if frontend.poll() is not None:
                    raise RuntimeError('Acceptance UI failed to start; see frontend.log')
                try:
                    with urllib.request.urlopen(env['WORKSPACE_LIVE_BASE'], timeout=1) as response:
                        if response.status == 200:
                            break
                except OSError:
                    time.sleep(.5)
            else:
                raise TimeoutError('Acceptance UI did not become ready')
            print('Real HTTP/UI acceptance running in isolated SQLite: ' + str(output), flush=True)
            script = 'test_supervision_live.cjs' if args.supervision_only else 'test_check_recovery_live.cjs' if args.check_recovery_only else 'test_writing_links_live.cjs' if args.writing_links_only else 'test_student_journey_live.cjs' if args.student_journey_only else 'test_writing_advice_live.cjs' if args.writing_advice_only else 'test_writing_relevance_live.cjs' if args.writing_real_matches_only else 'test_writing_matches_live.cjs' if args.writing_matches_only else 'test_knowledge_management_live.cjs' if args.knowledge_management_only else 'test_references_live.cjs' if args.references_only else 'test_writing_live.cjs' if args.writing_only else 'test_workspace_live.cjs'
            if args.combined_checks_only:
                script = 'test_combined_checks_live.cjs'
            if args.batch_assistant_only:
                script = 'test_batch_assistant_live.cjs'
            if args.batch_result_source:
                script = 'test_batch_result_live.cjs'
            if args.single_report_paper:
                script = 'test_single_report_live.cjs'
                env['WORKSPACE_LIVE_PAPER'] = str(args.single_report_paper)
            if args.knowledge_paper_discussion:
                script = 'test_knowledge_paper_discussion.cjs'
            if args.numeric_only:
                script = 'test_degree_numeric_live.cjs'
            result = subprocess.run([node, str(FRONT / 'scripts' / script)], cwd=FRONT, env=env,
                                    timeout=420, capture_output=True, text=True, encoding='utf-8', creationflags=flags)
            (output / 'browser.log').write_text(result.stdout + '\n' + result.stderr, encoding='utf-8')
            if result.returncode:
                print(result.stderr[-4000:], flush=True)
                raise RuntimeError('Live browser acceptance failed; artifacts retained at ' + str(output))
        if args.knowledge_paper_discussion:
            with app.app_context():
                assert not tool_snapshot() and FormatCheckFile.query.count() == 0
            print(json.dumps(dict(passed=True, tested_papers=2, new_checks=0, output=str(output)), ensure_ascii=False))
            return
        if args.single_report_paper:
            with app.app_context():
                assert len(before_discussion) == 6 and tool_snapshot() == before_discussion
                assert FormatCheckFile.query.count() == 1
            assert hashlib.sha256(args.single_report_paper.read_bytes()).digest() == input_hash
            print(json.dumps(dict(passed=True, paper_count=1, rounds=2, checks=6, added_by_chat=0, output=str(output)), ensure_ascii=False))
            return
        if args.batch_result_source:
            from agent.task_store import AgentTaskStore
            assert initial_saved == saved_rows() and source_hash == hashlib.sha256(source.read_bytes()).digest()
            assert not blocked_starts, blocked_starts
            with app.app_context(), AgentTaskStore()._connect() as connection:
                assert connection.execute('SELECT count(*) FROM agent_tool_runs').fetchone()[0] == 0
            print(json.dumps(dict(passed=True, same_saved_results=True, new_checks=0, output=str(output)), ensure_ascii=False))
            return
        if args.batch_assistant_only:
            from models import PaperCheckResult
            assert before == {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in samples.iterdir()}
            with app.app_context():
                job = BatchJob.query.one()
                assert job.status == 'completed' and job.processed == 2 and job.failed == 0
                assert {p.original_filename for p in PaperCheckResult.query.all()} == set(before)
                assert all(p.details_json.get('term_check', {}).get('status') == 'completed' for p in PaperCheckResult.query.all())
            reports = list((output / 'batches').rglob('*_result.json'))
            assert len(reports) == 2
            for report in reports:
                modules = json.loads(report.read_text(encoding='utf-8'))
                assert set(modules) == {'Title', 'Figure'} and not any(row.get('error') for row in modules.values())
            print(json.dumps({'passed': True, 'batch_count': 1, 'processed': 2, 'output': str(output)}, ensure_ascii=False), flush=True)
            return
        if args.numeric_only:
            with app.app_context():
                assert FormatCheckFile.query.count() == 2 and BatchJob.query.count() == 0
            print(json.dumps({'passed': True, 'suite': prefix, 'output': str(output)}, ensure_ascii=False), flush=True)
            return
        if args.combined_checks_only:
            from models import PaperCheckResult
            assert before == {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in samples.iterdir()}
            with app.app_context():
                assert FormatCheckFile.query.count() == 2
                assert BatchJob.query.count() == 1 and PaperCheckResult.query.count() == 2
                assert all(row.details_json.get('term_check', {}).get('status') == 'completed' for row in PaperCheckResult.query.all())
            print(json.dumps({'passed': True, 'suite': prefix, 'output': str(output)}, ensure_ascii=False), flush=True)
            return
        if args.supervision_only:
            from services.paper_check_history import PaperCheckHistory
            from services.supervision_links import SupervisionLinks
            from models import User
            assert before == {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in samples.iterdir()}
            with app.app_context():
                assert BatchJob.query.count() == 0 and FormatCheckFile.query.count() == 1
                owner = User.query.filter_by(username='acceptance_student').one()
                runs = PaperCheckHistory().catalog(owner.id, {'page_size': '100'})['items']
                assert len(runs) == 2 and all(row['status'] == 'completed' for row in runs)
                assert {row['kind'] for row in runs} == {'format', 'terms'}
                assert SupervisionLinks().get(owner.fs_uniquifier) is None
            (output / 'verification.json').write_text(json.dumps(dict(real_routes=True, real_master_detector=True,
                artificial_documents=True, paid_model_calls=0, production_mysql_used=False, source_originals_unchanged=True,
                paper_records=1, check_rounds=2, explicit_link_created=False), ensure_ascii=False, indent=2), encoding='utf-8')
            print(json.dumps({'passed': True, 'suite': prefix, 'output': str(output)}, ensure_ascii=False), flush=True)
            return
        if args.check_recovery_only:
            from services.paper_check_history import PaperCheckHistory
            from models import User
            artifacts = artifacts_verified(output)
            assert before == {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in samples.iterdir()}
            with app.app_context():
                assert BatchJob.query.count() == 0 and FormatCheckFile.query.count() == 4
                owner = User.query.filter_by(username='acceptance_student').one()
                runs = PaperCheckHistory().catalog(owner.id, {'page_size': '100'})['items']
                assert len(runs) == 8 and all(row['status'] == 'completed' for row in runs)
                assert len(recovery_calls) == 8
                assert all(sorted(row['modules']) == ['Table', 'Title'] for row in runs)
            (output / 'verification.json').write_text(json.dumps(dict(real_routes=True, real_master_detector=True,
                artificial_timing=True, detector_calls=recovery_calls, paid_model_calls=0, production_mysql_used=False,
                original_files_unchanged=True, paper_records=4, check_rounds=8, artifacts=artifacts), ensure_ascii=False, indent=2), encoding='utf-8')
            print(json.dumps({'passed': True, 'suite': prefix, 'output': str(output)}, ensure_ascii=False), flush=True)
            return
        if args.writing_links_only:
            from services.paper_check_history import PaperCheckHistory
            from services.writing_advice_history import WritingAdviceHistory
            from models import User
            artifacts = artifacts_verified(output)
            assert before == {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in samples.iterdir()}
            with app.app_context():
                assert BatchJob.query.count() == 0 and FormatCheckFile.query.count() == 4
                owner = User.query.filter_by(username='acceptance_student').one()
                runs = PaperCheckHistory().catalog(owner.id, {'page_size': '100'})['items']
                assert len(runs) == 12 and sum(bool(row['writingOrigin']) for row in runs) == 4
                assert all(sorted(row['modules']) == ['Table', 'Title'] for row in runs)
                history = WritingAdviceHistory()
                assert history.database.is_relative_to(output)
                with history.connect() as connection:
                    rows = connection.execute('SELECT snapshot_json,deleted_at FROM writing_advice_history').fetchall()
                assert len(rows) == 4 and all(row['snapshot_json'] is None and row['deleted_at'] for row in rows)
            (output / 'verification.json').write_text(json.dumps(dict(real_routes=True, real_master_detector=True,
                artificial_saved_advice=True, actual_model_generation=False, paid_model_calls=0,
                production_mysql_used=False, source_originals_unchanged=True, paper_records=4, check_rounds=12,
                explicitly_linked_rounds=4, deleted_advice_body_removed=True, artifacts=artifacts), ensure_ascii=False, indent=2), encoding='utf-8')
            print(json.dumps({'passed': True, 'suite': prefix, 'output': str(output)}, ensure_ascii=False), flush=True)
            return
        if args.student_journey_only:
            artifacts = artifacts_verified(output)
            assert before == {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in samples.iterdir()}
            from services.paper_check_history import PaperCheckHistory
            from models import User
            with app.app_context():
                assert BatchJob.query.count() == 0
                assert FormatCheckFile.query.count() == 4, 'Writing attachments must never become detector papers'
                owner = User.query.filter_by(username='acceptance_student').one().id
                runs = PaperCheckHistory().catalog(owner, {'page_size': '100'})['items']
                assert len(runs) == 8
                assert all(row['kind'] == 'format' and sorted(row['modules']) == ['Table', 'Title'] for row in runs)
                assert len({row['fileId'] for row in runs}) == 4
            (output / 'verification.json').write_text(json.dumps(dict(real_routes=True, real_master_detector=True,
                artificial_documents=True, production_mysql_used=False, paid_model_calls=0,
                writing_attachments_not_used_as_papers=True, source_originals_unchanged=True,
                paper_records=4, check_rounds=8, artifacts=artifacts), ensure_ascii=False, indent=2), encoding='utf-8')
            print(json.dumps({'passed': True, 'suite': prefix, 'output': str(output)}, ensure_ascii=False), flush=True)
            return
        if args.writing_only or args.references_only or args.knowledge_management_only or args.writing_matches_only or args.writing_real_matches_only or args.writing_advice_only:
            if args.writing_advice_only:
                (output / 'model_stub_calls.json').write_text(json.dumps({'model_stub': True, 'paid_model_calls': 0, 'calls': advice_calls}, ensure_ascii=False, indent=2), encoding='utf-8')
            if source_fingerprints:
                assert all(hashlib.sha256(Path(path).read_bytes()).hexdigest() == value for path, value in source_fingerprints.items())
                (output / 'source_integrity.json').write_text(json.dumps(dict(source_sha256=source_fingerprints,
                    source_files_unchanged=True, production_mysql_used=False, private_uploads_included=False), indent=2), encoding='utf-8')
            with app.app_context():
                assert FormatCheckFile.query.count() == 0
                assert BatchJob.query.count() == 0
                if args.writing_advice_only:
                    from services.writing_advice_history import WritingAdviceHistory
                    history = WritingAdviceHistory()
                    assert history.database.is_relative_to(output)
                    with history.connect() as connection:
                        records = connection.execute('SELECT deleted_at,snapshot_json,title FROM writing_advice_history').fetchall()
                    assert len(records) == 8
                    assert all(row['deleted_at'] and row['snapshot_json'] is None and not row['title'] for row in records)
                    (output / 'history_verification.json').write_text(json.dumps(dict(isolated_history_db=True,
                        deleted_snapshots_removed=True, tombstones=len(records), paid_model_calls=0)), encoding='utf-8')
                if args.knowledge_management_only:
                    from services.knowledge_catalog import KnowledgeCatalog
                    catalog = KnowledgeCatalog()
                    with catalog.connect() as connection:
                        rows = connection.execute('SELECT * FROM knowledge_resources').fetchall()
                    assert len(rows) == 8
                    assert sum(row['removed'] for row in rows) == 4
                    assert all(Path(row['path']).is_file() for row in rows), 'Removal must retain original files'
                    assert all(row['category'] == 'templates' and row['kind'] == 'excellent_paper' for row in rows)
            print(json.dumps({'passed': True, 'suite': prefix, 'output': str(output)}, ensure_ascii=False), flush=True)
            return
        artifacts = artifacts_verified(output)
        assert before == {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in samples.iterdir()}
        with app.app_context():
            from models import PaperCheckResult
            batches = [{'id': b.id, 'status': b.status, 'processed': b.processed, 'total': b.total_papers}
                       for b in BatchJob.query.all()]
            assert batches and all(b['status'] == 'completed' and b['processed'] == b['total'] for b in batches)
            file_count = FormatCheckFile.query.count()
            source_hashes = set(before.values())
            originals = [record.temp_file_path for record in FormatCheckFile.query.all()]
            originals += [record.original_path for record in PaperCheckResult.query.all()]
            assert all(hashlib.sha256(Path(path).read_bytes()).hexdigest() in source_hashes for path in originals)
            from agent.task_store import AgentTaskStore
            with AgentTaskStore()._connect() as connection:
                runs = connection.execute("SELECT r.owner_id,count(*) AS count FROM agent_tool_runs t JOIN agent_requests r ON t.task_id=r.task_id WHERE t.action='format_check' GROUP BY r.owner_id").fetchall()
            users = {user.username: str(user.id) for user in User.query.all()}
            owner_runs = {str(row['owner_id']): row['count'] for row in runs}
            assert owner_runs == {users['acceptance_student']: 2, users['acceptance_supervisor']: 1}, owner_runs
            assert file_count == 2, 'Student and supervisor originals must be separately saved'
        evidence = {'mode': 'real_routes_real_checker_real_async_worker', 'database': 'isolated_sqlite',
                    'artificial_documents': True, 'external_model_calls': False, 'source_originals_unchanged': True,
                    'word_records': file_count, 'owner_format_runs': owner_runs, 'batches': batches, 'artifacts': artifacts, 'output': str(output)}
        (output / 'verification.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({'passed': True, 'output': str(output), 'batches': batches,
                          'artifacts': len(artifacts)}, ensure_ascii=False), flush=True)
    finally:
        if frontend and frontend.poll() is None:
            frontend.terminate()
            try:
                frontend.wait(timeout=10)
            except subprocess.TimeoutExpired:
                frontend.kill(); frontend.wait(timeout=10)
        server.shutdown(); server.server_close(); thread.join(timeout=10)


if __name__ == '__main__':
    main()
