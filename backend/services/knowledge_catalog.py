"""Local catalog plus explicitly indexed school sources; no detector writes."""

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from uuid import uuid4
from zipfile import ZipFile, BadZipFile

from flask import current_app
from agent.knowledge_search import PaperKnowledge
from services.knowledge_terms import TermKnowledge
from services.knowledge_papers import PaperResources, is_archived_reference

BACKEND = Path(__file__).resolve().parents[1]
TEMPLATES = BACKEND / 'services' / 'Chinese_paper_detect_templates'
CATEGORIES = [
    {'id': 'templates', 'name': '模板与优秀论文', 'kinds': [
        {'id': 'school_template', 'name': '学校论文模板'},
        {'id': 'excellent_paper', 'name': '论文参考'},
        {'id': 'project_template', 'name': '项目现用模板'}]},
    {'id': 'terms', 'name': '专业术语库', 'kinds': [
        {'id': 'glossary', 'name': '专业术语词表'},
        {'id': 'terminology_standard', 'name': '术语标准与释义'},
        {'id': 'corpus_statistics', 'name': '词项DF/IDF统计'},
        {'id': 'stopwords', 'name': '停用词表'}]},
    {'id': 'standards', 'name': '论文专业规范', 'kinds': [
        {'id': 'writing_standard', 'name': '论文写作规范'},
        {'id': 'structure', 'name': '论文结构'},
        {'id': 'references', 'name': '参考文献'}]},
]
BUILTINS = {
    'project-templates': ('templates', 'project_template', '项目现用中文论文格式模板',
                          sorted(p.stem for p in TEMPLATES.glob('*.json'))),
    'project-structure': ('standards', 'structure', '项目论文结构与目录配置', ['Content', 'TOC']),
    'project-references': ('standards', 'references', '项目参考文献格式配置', ['References']),
}
SUFFIXES = {'.pdf', '.docx', '.xlsx', '.csv', '.json', '.txt', '.md'}


def kind_label(category, kind):
    return next((item['name'] for group in CATEGORIES if group['id'] == category
                 for item in group['kinds'] if item['id'] == kind), None)


def paper_year(item):
    paper = item.get('paper') or {}
    return paper.get('year', paper.get('selection_year', ''))


def paper_browse_key(item):
    paper = item.get('paper') or {}
    year = str(paper_year(item) or paper.get('cohort') or '')
    return (not str(paper.get('degree', '')).startswith('本科'), not bool(item.get('reference_pdf')),
            -int(year) if year.isascii() and year.isdigit() else 0, item['title'], item['id'])


def resource_search_text(item):
    paper = item.get('paper') or {}
    return ' '.join(str(value or '') for value in (item['title'], item['source'], item['description'],
        paper.get('author'), *(paper.get('authors') or ()), paper.get('discipline'), paper.get('school'))).lower()


def builtin_resource(key):
    spec = BUILTINS.get(key)
    if spec is None:
        raise ValueError('资料不存在或无权访问。')
    category, kind, title, modules = spec
    content = {'资料性质': '项目现有配置，尚未核验为学校或期刊正式规范。', '模块': {}}
    modified = 0
    for module in modules:
        path = TEMPLATES / (module + '.json')
        content['模块'][module] = json.loads(path.read_text(encoding='utf-8-sig'))
        modified = max(modified, path.stat().st_mtime)
    raw = json.dumps(content, ensure_ascii=False, indent=2).encode('utf-8')
    digest = hashlib.sha256(raw).hexdigest()
    return {'id': key, 'category': category, 'kind': kind, 'kind_name': kind_label(category, kind),
            'title': title, 'source': '本项目检测模板', 'version': digest[:12],
            'description': '现有项目配置的只读展示，不作为已核验的学校正式文件。',
            'filename': key + '.json', 'file_type': 'JSON', 'size': len(raw), 'sha256': digest,
            'created_at': datetime.fromtimestamp(modified, timezone.utc).isoformat(),
            'shared': True, 'builtin': True, 'can_remove': False, 'validation': '项目配置', '_content': raw}


class KnowledgeCatalog:
    def __init__(self):
        self.knowledge = PaperKnowledge(current_app.config.get('AGENT_KNOWLEDGE_DIR'))
        self.terms = TermKnowledge(current_app.config.get('KNOWLEDGE_TERM_DIR'))
        self.papers = PaperResources(current_app.config.get('KNOWLEDGE_PAPER_DIR'))
        self.root = Path(current_app.config.get('KNOWLEDGE_UPLOAD_FOLDER', BACKEND / 'uploads/knowledge')).resolve()
        self.database = Path(current_app.config.get('KNOWLEDGE_CATALOG_DB', BACKEND / 'instance/knowledge_catalog.sqlite3'))
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as database:
            database.execute('''CREATE TABLE IF NOT EXISTS knowledge_resources (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, category TEXT NOT NULL, kind TEXT NOT NULL,
                title TEXT NOT NULL, source TEXT NOT NULL, version TEXT NOT NULL, description TEXT NOT NULL,
                filename TEXT NOT NULL, path TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL,
                shared INTEGER NOT NULL, created_at TEXT NOT NULL, removed INTEGER NOT NULL DEFAULT 0)''')

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(str(self.database), timeout=15)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def public(row, owner):
        result = {key: row[key] for key in ('id', 'category', 'kind', 'title', 'source', 'version',
                                           'description', 'filename', 'size', 'sha256', 'created_at')}
        result.update(kind_name=kind_label(row['category'], row['kind']), builtin=False,
                      file_type=Path(row['filename']).suffix[1:].upper(), shared=bool(row['shared']),
                      can_remove=row['owner'] == str(owner), validation='上传资料，待核验')
        return result

    def catalog(self, owner, category='', kind='', query='', offset=0, limit=20, year='', file_type=''):
        if category and category not in {group['id'] for group in CATEGORIES}:
            raise ValueError('资料分类不正确。')
        if kind and not kind_label(category, kind):
            raise ValueError('资料类型不正确。')
        if len(query) > 200 or offset < 0 or not 1 <= limit <= 100:
            raise ValueError('查询参数超出范围。')
        papers_only = category == 'templates' and kind == 'excellent_paper'
        if (year or file_type) and not papers_only:
            raise ValueError('年度和文件类型筛选仅适用于优秀论文。')
        if year and (not isinstance(year, str) or not year.isascii() or not year.isdecimal() or len(year) != 4 or not 1900 <= int(year) <= 2100):
            raise ValueError('论文评选年度不正确。')
        file_type = file_type.upper()
        if file_type and file_type != '题录' and '.' + file_type.lower() not in SUFFIXES | {'.caj'}:
            raise ValueError('论文文件类型不正确。')
        base = 'removed=0 AND (owner=? OR shared=1)'
        parameters = [str(owner)]
        where = base
        for field, value in (('category', category), ('kind', kind)):
            if value:
                where += ' AND ' + field + '=?'
                parameters.append(value)
        # Uploaded resources do not carry verified selection-year metadata.
        if year:
            where += ' AND 0=1'
        if file_type:
            suffix = '.' + file_type.lower()
            where += ' AND lower(substr(filename, -?))=?'
            parameters.extend((len(suffix), suffix))
        if query:
            where += " AND instr(lower(title || ' ' || source || ' ' || description),lower(?))>0"
            parameters.append(query)
        from services.paper_reference_index import PaperReferenceIndex
        index = PaperReferenceIndex()
        curated = index.curated_papers()
        paper_states = index.states(curated)
        builtins = [{**row, **paper_states.get(row['id'], {})} for row in curated] + self.knowledge.resources() + self.terms.resources() + [builtin_resource(key) for key in BUILTINS]
        # Reorder the paper portion before pagination, including the mixed templates tab.
        if not query:
            builtins[:len(curated)] = sorted(builtins[:len(curated)], key=paper_browse_key)
        eligible = [item for item in builtins if (not category or item['category'] == category)
                    and (not kind or item['kind'] == kind)
                    and (not year or str(paper_year(item)) == year)
                    and (not file_type or item['file_type'].upper() == file_type or file_type == 'PDF' and item.get('reference_pdf'))]
        filtered = [item for item in eligible if not query or query.lower() in resource_search_text(item)]
        if papers_only and query:
            # Keep readable originals above notices when the catalog grows.
            filtered.sort(key=lambda item: (bool(item.get('reference_pdf')), paper_year(item) or 0), reverse=True)
        selected = filtered[offset:offset + limit]
        with self.connect() as database:
            count = database.execute('SELECT COUNT(*) FROM knowledge_resources WHERE ' + where, parameters).fetchone()[0]
            rows = database.execute('SELECT * FROM knowledge_resources WHERE ' + where +
                ' ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?',
                [*parameters, limit - len(selected), max(0, offset - len(filtered))]).fetchall()
            counts = {row['category']: row['amount'] for row in database.execute(
                'SELECT category,COUNT(*) AS amount FROM knowledge_resources WHERE ' + base + ' GROUP BY category',
                [str(owner)])}
            paper_files = database.execute('SELECT filename FROM knowledge_resources WHERE ' + base +
                " AND category='templates' AND kind='excellent_paper'", [str(owner)]).fetchall() if papers_only else []
        if papers_only and not (filtered or count) and sum(char.isalnum() for char in query) >= 4 and eligible:
            from services.local_paper_catalog_embeddings import catalog_semantic_matches
            by_id = {item['id']: item for item in eligible}
            try:
                ranked = catalog_semantic_matches(index.database, curated, set(by_id), query)
            except (ImportError, OSError, RuntimeError, ValueError):
                ranked = []
                current_app.logger.debug('Local catalog semantic fallback unavailable')
            filtered = [{**by_id[key], 'catalog_match': 'semantic'} for key in ranked]
            selected = filtered[offset:offset + limit]
        for item in builtins:
            counts[item['category']] = counts.get(item['category'], 0) + 1
        result = {'items': [{k: v for k, v in item.items() if not k.startswith('_')} for item in selected]
                         + [self.public(dict(row), owner) for row in rows],
                'total': len(filtered) + count, 'counts': counts, 'categories': CATEGORIES,
                'index_status': 'local_fulltext' if self.knowledge.documents() else 'not_built',
                'indexed_resources': len(self.knowledge.documents()), 'detector_linked': False}
        states = index.states([row for row in result['items'] if not row['builtin']])
        result['items'] = [{**row, **states.get(row['id'], {})} for row in result['items']]
        result['indexed_reference_papers'] = len(index.states(self.writing_resources(owner, include_paper_state=False)))
        if papers_only:
            papers = [item for item in builtins if item['category'] == 'templates' and item['kind'] == 'excellent_paper']
            years = {paper_year(item) for item in papers}
            formats = {item['file_type'].upper() for item in papers}
            if any(item.get('reference_pdf') for item in papers):
                formats.add('PDF')
            formats.update(Path(row['filename']).suffix[1:].upper() for row in paper_files)
            result['paper_filters'] = {'years': sorted((value for value in years if type(value) is int and 1900 <= value <= 2100), reverse=True),
                'file_types': sorted(formats)}
        return result

    def get(self, owner, resource_id):
        with self.connect() as database:
            row = database.execute('SELECT * FROM knowledge_resources WHERE id=? AND removed=0 AND (owner=? OR shared=1)',
                                   (resource_id, str(owner))).fetchone()
        if not row:
            raise ValueError('资料不存在或无权访问。')
        return dict(row)

    def writing_resources(self, owner, include_paper_state=True):
        """Visible writing sources only; executable project configurations are not school evidence."""
        from services.paper_reference_index import PaperReferenceIndex
        index = PaperReferenceIndex()
        allowed = {'templates': {'school_template', 'excellent_paper'},
                   'standards': {'writing_standard', 'structure', 'references'}}
        curated = self.knowledge.resources() + index.curated_papers()
        selected = [item for item in curated if item.get('kind') in allowed.get(item.get('category'), set())]
        with self.connect() as database:
            rows = database.execute('''SELECT * FROM knowledge_resources
                WHERE removed=0 AND (owner=? OR shared=1)
                AND ((category='templates' AND kind IN ('school_template','excellent_paper'))
                  OR (category='standards' AND kind IN ('writing_standard','structure','references')))
                ORDER BY created_at DESC,id DESC''', (str(owner),)).fetchall()
        resources = [{key: value for key, value in item.items() if not key.startswith('_')} for item in selected] + [self.public(dict(row), owner) for row in rows]
        if include_paper_state and any(row['kind'] == 'excellent_paper' for row in resources):
            states = index.states(resources)
            resources = [{**row, **states.get(row['id'], {})} for row in resources]
        return resources

    def safe_path(self, row):
        path = Path(row['path']).resolve()
        if not path.is_relative_to(self.root) or not path.is_file():
            raise ValueError('资料文件不存在或存储位置不正确。')
        return path

    def upload(self, owner, form, upload):
        values = {}
        for name, limit in (('title', 200), ('source', 300), ('version', 80), ('description', 2000)):
            value = form.get(name, '').strip()
            if len(value) > limit or (name in {'title', 'source'} and not value):
                raise ValueError('资料名称、来源不能为空，且各字段不能超出长度限制。')
            values[name] = value
        category, kind = form.get('category'), form.get('kind')
        if not kind_label(category, kind):
            raise ValueError('请选择有效的资料分类与类型。')
        filename = Path(upload.filename or '').name if upload else ''
        suffix = Path(filename).suffix.lower()
        if not filename or len(filename) > 255 or suffix not in SUFFIXES:
            raise ValueError('请选择PDF、DOCX、XLSX、CSV、JSON、TXT或MD资料。')
        shared = form.get('shared', 'false')
        if shared not in {'true', 'false'}:
            raise ValueError('资料可见范围不正确。')
        resource_id = uuid4().hex
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / (resource_id + suffix)
        try:
            digest, size = hashlib.sha256(), 0
            with path.open('xb') as output:
                while True:
                    chunk = upload.stream.read(65536)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > 20 * 1024 * 1024:
                        raise ValueError('单份资料不能超过20MB。')
                    digest.update(chunk)
                    output.write(chunk)
            if not size:
                raise ValueError('不能上传空文件。')
            if suffix in {'.docx', '.xlsx'}:
                with ZipFile(path) as package:
                    main = 'word/document.xml' if suffix == '.docx' else 'xl/workbook.xml'
                    if main not in package.namelist() or sum(item.file_size for item in package.infolist()) > 100 * 1024 * 1024:
                        raise ValueError('Office文件结构不正确或解压体积超过100MB。')
            if suffix == '.pdf':
                with path.open('rb') as stream:
                    if not stream.read(1024).lstrip().startswith(b'%PDF-'):
                        raise ValueError('上传内容不是有效PDF。')
            with self.connect() as database:
                database.execute('INSERT INTO knowledge_resources VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)',
                    (resource_id, str(owner), category, kind, values['title'], values['source'], values['version'],
                     values['description'], filename, str(path), size, digest.hexdigest(), int(shared == 'true'),
                     datetime.now(timezone.utc).isoformat()))
            return self.public(self.get(owner, resource_id), owner)
        except BadZipFile as exc:
            path.unlink(missing_ok=True)
            raise ValueError('Office文件内容不正确。') from exc
        except Exception:
            path.unlink(missing_ok=True)
            raise

    def remove(self, owner, resource_id):
        with self.connect() as database:
            changed = database.execute('UPDATE knowledge_resources SET removed=1 WHERE id=? AND owner=? AND removed=0',
                                       (resource_id, str(owner))).rowcount
        if not changed:
            raise ValueError('资料不存在，或你不是该资料的上传者。')

    def preview(self, owner, resource_id, query='', offset=0, limit=25):
        if resource_id in {row['id'] for row in self.terms.resources()}:
            return self.terms.preview(resource_id, query, offset, limit)
        if is_archived_reference(resource_id):
            from services.paper_reference_index import PaperReferenceIndex
            index = PaperReferenceIndex()
            resource = index.curated_paper(resource_id)
            state = index.states([resource]).get(resource_id, {})
            return {'resource': {**resource, **state}, 'kind': 'paper', 'text': '', 'truncated': False}
        if resource_id in BUILTINS:
            row = builtin_resource(resource_id)
            return {'resource': {k: v for k, v in row.items() if not k.startswith('_')},
                    'kind': 'text', 'text': row['_content'].decode('utf-8'), 'truncated': False}
        if resource_id in {row['id'] for row in self.knowledge.documents()}:
            return self.knowledge.preview(resource_id)
        row = self.get(owner, resource_id)
        path = self.safe_path(row)
        result = {'resource': self.public(row, owner), 'kind': 'file', 'text': '', 'truncated': False}
        suffix = path.suffix
        if suffix == '.docx':
            from docx import Document
            document = Document(path)
            text = '\n'.join(p.text for p in document.paragraphs)
            result.update(kind='text', text=text[:16000], truncated=len(text) > 16000)
        elif suffix == '.xlsx':
            from openpyxl import load_workbook
            workbook = load_workbook(path, read_only=True, data_only=True)
            try:
                sheet = workbook.worksheets[0]
                result.update(kind='table', rows=[[str(cell) if cell is not None else '' for cell in row]
                    for row in sheet.iter_rows(min_row=1, max_row=min(sheet.max_row or 31, 31), max_col=10, values_only=True)],
                    truncated=(sheet.max_row or 0) > 31 or (sheet.max_column or 0) > 10)
            finally:
                workbook.close()
        elif suffix in {'.csv', '.txt', '.json', '.md'}:
            with path.open('rb') as stream:
                raw = stream.read(65537)
            truncated = len(raw) > 65536
            raw = raw[:65536]
            try:
                text = raw.decode('utf-8-sig')
            except UnicodeDecodeError:
                text = raw.decode('gb18030', errors='replace')
            if suffix == '.csv':
                import csv
                from io import StringIO
                rows = []
                for index, row in enumerate(csv.reader(StringIO(text))):
                    if index >= 31:
                        truncated = True
                        break
                    rows.append(row[:10])
                    truncated = truncated or len(row) > 10
                result.update(kind='table', rows=rows, truncated=truncated)
            else:
                result.update(kind='text', text=text[:16000], truncated=truncated or len(text) > 16000)
        return result
