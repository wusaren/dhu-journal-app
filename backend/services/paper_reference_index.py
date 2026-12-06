"""Owner-visible reference-paper text and human-confirmed profiles, separate from school rules."""

from array import array
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import math
import re
from pathlib import Path
from shutil import copyfile
import sqlite3
from uuid import uuid4

from flask import current_app
from agent.knowledge_search import citation_id, search_terms
from agent.writing_research import OUTCOME_LABELS, outcome_type
from services.paper_reference_parser import MAX_LOCAL_PDF_CHUNKS, parse_reference
from services.reference_structure import store_structure
from services.knowledge_papers import (DEGREE_NOTICE_ID, PaperResources, file_hash, is_archived_reference, open_paper_entry,
                                       open_paper_resource, paper_resource, validate_paper_entry)


BACKEND = Path(__file__).resolve().parents[1]
MAX_CURATED_LOCAL_PDF_MB = 100
MAX_CURATED_LOCAL_TEXT = 320000
MAX_CURATED_LOCAL_CHUNKS = 384
OUTCOME_SUGGESTIONS = (BACKEND / 'configs/reference_outcome_suggestions.json',
                       BACKEND / 'scripts/data/writing_reference_trial_labels.json')
PDF_PASSAGE_LOCATION = re.compile(r' · 第\d+页第\d+行')
NON_EVIDENCE_SECTIONS = {'章节标题索引', '目录', '目次', '图目录', '表目录', '图表清单', '插图清单', '附表清单', '参考文献', 'tableofcontents', 'references'}


class ReferenceConflict(ValueError):
    pass


def normalized_vector(values, dimension=None):
    if (not isinstance(values, (list, tuple, array)) or not 2 <= len(values) <= 4096
            or dimension is not None and len(values) != dimension
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in values)):
        raise ValueError('Invalid embedding vector')
    norm = math.sqrt(math.fsum(v * v for v in values))
    if not norm or not math.isfinite(norm):
        raise ValueError('Invalid embedding norm')
    return array('f', (v / norm for v in values))


def reviewable_passage(section):
    heading = ''.join(section.partition(' · ')[0].split()).casefold()
    return bool(PDF_PASSAGE_LOCATION.search(section)) and heading not in NON_EVIDENCE_SECTIONS


def outcome_review_status(review):
    if review is None:
        return 'unreviewed'
    return 'cleared' if review['outcome_type'] == 'unspecified' else 'confirmed'


def load_outcome_suggestions():
    configured = current_app.config.get('PAPER_OUTCOME_SUGGESTIONS')
    result = {}
    for path in OUTCOME_SUGGESTIONS if configured is None else (Path(configured),):
        try:
            samples = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if not isinstance(samples, list):
            continue
        for sample in samples:
            if not isinstance(sample, dict):
                continue
            key, digest = sample.get('resource_id'), sample.get('sha256')
            kind, ids, rationale = sample.get('outcome_type'), sample.get('evidence_ids'), sample.get('rationale')
            if (isinstance(key, str) and isinstance(digest, str) and re.fullmatch(r'[a-f0-9]{64}', digest)
                    and isinstance(kind, str) and kind in OUTCOME_LABELS and kind != 'unspecified'
                    and isinstance(ids, list) and 1 <= len(ids) <= 4
                    and all(isinstance(item, str) and re.fullmatch(r'K[a-f0-9]{12}', item) for item in ids)
                    and len(set(ids)) == len(ids) and isinstance(rationale, str) and 1 <= len(rationale.strip()) <= 500):
                result.setdefault((key, digest), {'outcome_type': kind, 'evidence_ids': ids, 'rationale': rationale})
    return result


def verify_outcome_suggestion(suggestion, chunks):
    if suggestion:
        eligible = {chunk['citation_id'] for chunk in chunks if reviewable_passage(chunk['section'])}
        if set(suggestion['evidence_ids']) <= eligible:
            return suggestion
    return None


def reference_database_path():
    backend = Path(__file__).resolve().parents[1]
    default = Path(current_app.config.get('KNOWLEDGE_CATALOG_DB', backend / 'instance/knowledge_catalog.sqlite3')).parent / 'paper_references.sqlite3'
    return Path(current_app.config.get('PAPER_REFERENCE_DB', default)).resolve()


class PaperReferenceIndex:
    def __init__(self):
        self.database = reference_database_path()
        self.archive = PaperResources(current_app.config.get('KNOWLEDGE_PAPER_DIR'))
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS reference_documents (
                id TEXT PRIMARY KEY, sha256 TEXT NOT NULL, revision INTEGER NOT NULL,
                profile_json TEXT NOT NULL, headings_json TEXT NOT NULL, characters INTEGER NOT NULL,
                updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS reference_chunks (
                id INTEGER PRIMARY KEY, document_id TEXT NOT NULL, ordinal INTEGER NOT NULL,
                citation_id TEXT UNIQUE NOT NULL, section TEXT NOT NULL, text TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS reference_chunks_document ON reference_chunks(document_id);
                CREATE VIRTUAL TABLE IF NOT EXISTS reference_fts USING fts5(section_terms,text_terms,tokenize='unicode61');
                CREATE TABLE IF NOT EXISTS reference_pdf_sources (
                document_id TEXT PRIMARY KEY, archive_sha256 TEXT NOT NULL, sha256 TEXT NOT NULL UNIQUE,
                filename TEXT NOT NULL, size INTEGER NOT NULL, page_count INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS reference_pdf_catalog (
                id TEXT PRIMARY KEY, title TEXT NOT NULL, author TEXT NOT NULL, discipline TEXT NOT NULL, created_at TEXT NOT NULL,
                UNIQUE(title,author));
                CREATE TABLE IF NOT EXISTS reference_open_publication (
                id TEXT PRIMARY KEY, publication_json TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS reference_cohort_metadata (
                id TEXT PRIMARY KEY, resource_json TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS reference_notice_pdf_permissions (
                document_id TEXT PRIMARY KEY, sha256 TEXT NOT NULL, authorization_ref TEXT NOT NULL,
                downloadable INTEGER NOT NULL CHECK(downloadable IN (0,1)),
                model_excerpts INTEGER NOT NULL CHECK(model_excerpts IN (0,1)));
                CREATE TABLE IF NOT EXISTS reference_outcome_reviews (
                document_id TEXT NOT NULL, revision INTEGER NOT NULL, sha256 TEXT NOT NULL,
                reviewer_scope TEXT NOT NULL, outcome_type TEXT NOT NULL, evidence_ids_json TEXT NOT NULL,
                reviewed_at TEXT NOT NULL, PRIMARY KEY(document_id,revision));
                CREATE TABLE IF NOT EXISTS reference_structure_v1 (
                    document_id TEXT NOT NULL, sha256 TEXT NOT NULL, outline_json TEXT NOT NULL,
                    reading_json TEXT NOT NULL DEFAULT '[]', read_state TEXT NOT NULL DEFAULT 'pending',
                    PRIMARY KEY(document_id,sha256));
                CREATE TABLE IF NOT EXISTS reference_chapter_profiles_v1 (
                    document_id TEXT NOT NULL, sha256 TEXT NOT NULL, cards_json TEXT NOT NULL,
                    PRIMARY KEY(document_id,sha256));
                CREATE TABLE IF NOT EXISTS reference_vectors (
                document_id TEXT NOT NULL, citation_id TEXT NOT NULL, revision INTEGER NOT NULL,
                model TEXT NOT NULL, dimension INTEGER NOT NULL, vector BLOB NOT NULL,
                PRIMARY KEY(document_id,citation_id));''')

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.database, timeout=15)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def source(self, owner, resource_id, expected=None):
        if is_archived_reference(resource_id):
            row, path = self.pdf_asset(resource_id)
        else:
            from services.knowledge_catalog import KnowledgeCatalog
            catalog = KnowledgeCatalog()
            row = catalog.get(owner, resource_id)
            if row['kind'] != 'excellent_paper':
                raise ValueError('仅参考论文可建立此正文索引。')
            path = catalog.safe_path(row)
            if file_hash(path) != row['sha256']:
                raise ReferenceConflict('原件与收录版本不一致，未使用旧索引代替。')
        if expected is not None and expected != row['sha256']:
            raise ReferenceConflict('资料版本已变化，请重新核对。')
        return row, path

    def _pdf_path(self, digest):
        folder = (self.archive.root / 'pdf').resolve()
        path = (folder / (digest + '.pdf')).resolve()
        if not folder.is_relative_to(self.archive.root) or not path.is_relative_to(folder):
            raise ValueError('PDF 原件存储位置不正确。')
        return path

    @staticmethod
    def _pdf_metadata(db, item):
        if not item.get('paper'):
            return None
        row = db.execute('''SELECT p.sha256,p.filename,p.size,p.page_count FROM reference_pdf_sources p
            JOIN reference_documents d ON d.id=p.document_id AND d.sha256=p.sha256
            WHERE p.document_id=? AND p.archive_sha256=?''', (item['id'], item.get('archive_sha256', item['sha256']))).fetchone()
        if row is None:
            return None
        result = dict(row)
        if DEGREE_NOTICE_ID.fullmatch(item['id']):
            policy = db.execute('''SELECT downloadable, model_excerpts FROM reference_notice_pdf_permissions
                                  WHERE document_id=? AND sha256=?''', (item['id'], row['sha256'])).fetchone()
            if policy is None:
                return None
            result.update(downloadable=bool(policy['downloadable']), model_excerpts=bool(policy['model_excerpts']))
        return result

    def curated_papers(self, *, include_english=None):
        if include_english is None:
            include_english = current_app.config.get('INCLUDE_ENGLISH_REFERENCE_PAPERS', False)
        archived = self.archive.resources()
        archived_ids = {row['id'] for row in archived}
        fulltext_degrees = self.archive.fulltext_required_degrees()
        with self.connect() as db:
            if fulltext_degrees:
                archived = [row for row in archived
                            if row.get('content_index') != 'catalog_only'
                            or (row.get('paper') or {}).get('degree') not in fulltext_degrees
                            or self._pdf_metadata(db, row)]
            pdfs = db.execute('''SELECT c.*,p.filename,p.size,p.sha256,o.publication_json FROM reference_pdf_catalog c
                JOIN reference_pdf_sources p ON p.document_id=c.id AND p.archive_sha256=p.sha256
                JOIN reference_documents d ON d.id=c.id AND d.sha256=p.sha256
                LEFT JOIN reference_open_publication o ON o.id=c.id
                ORDER BY c.id''').fetchall()
            cohorts = [json.loads(row[0]) for row in db.execute('''SELECT c.resource_json FROM reference_cohort_metadata c
                JOIN reference_documents d ON d.id=c.id JOIN reference_pdf_sources p ON p.document_id=c.id AND p.sha256=d.sha256
                JOIN reference_notice_pdf_permissions a ON a.document_id=c.id AND a.sha256=d.sha256 ORDER BY c.id''')]
        return archived + cohorts + [open_paper_resource(row, json.loads(row['publication_json'])) if row['publication_json'] else
                           paper_resource(dict(row), file_type='PDF', size=row['size'], digest=row['sha256'], created=row['created_at'])
                           for row in pdfs if row['id'] not in archived_ids and (include_english or not row['publication_json'])]

    def curated_paper(self, resource_id):
        row = next((row for row in self.curated_papers() if row['id'] == resource_id), None)
        if row is None:
            raise ValueError('论文资料不存在。')
        return row

    def pdf_asset(self, resource_id):
        resource = self.curated_paper(resource_id)
        with self.connect() as db:
            pdf = self._pdf_metadata(db, resource)
        if pdf is None:
            raise ValueError('该论文还没有关联 PDF。')
        path = self._pdf_path(pdf['sha256'])
        if not path.is_file() or file_hash(path) != pdf['sha256']:
            raise ReferenceConflict('PDF 原件不存在或与收录版本不一致。')
        return {**resource, **pdf, 'file_type': 'PDF', 'reference_pdf': pdf, 'owner': None,
                'archive_sha256': resource['sha256']}, path

    def attach_archive_pdf(self, resource_id, path):
        resource, _ = self.archive.asset(resource_id)
        return self._install_pdf(path, resource=resource)

    def attach_notice_pdf(self, resource_id, path, *, authorization_ref, downloadable=False, model_excerpts=True):
        if not DEGREE_NOTICE_ID.fullmatch(resource_id):
            raise ValueError('请选择已有的中文学位论文题录。')
        if (not isinstance(authorization_ref, str) or not 3 <= len(authorization_ref.strip()) <= 300
                or any(ord(char) < 32 for char in authorization_ref) or type(downloadable) is not bool
                or type(model_excerpts) is not bool):
            raise ValueError('请登记授权或许可的核验编号，再关联全文。')
        resource = self.archive.resource(resource_id)
        return self._install_pdf(path, resource=resource, notice_permissions=(authorization_ref.strip(), downloadable, model_excerpts))

    def add_catalog_pdf(self, entry, path):
        validate_paper_entry(entry)
        if entry['filename'] != Path(path).name:
            raise ValueError('PDF 文件名与核验清单不一致。')
        return self._install_pdf(path, entry=entry)

    def add_open_pdf(self, entry, path):
        publication = open_paper_entry(entry)
        if entry['filename'] != Path(path).name:
            raise ValueError('PDF 文件名与出版清单不一致。')
        return self._install_pdf(path, entry=entry, publication=publication)

    def add_cohort_pdf(self, path, title, cohort, outcome, *, cover_review=None, downloadable=False, authorization_ref=None):
        if type(downloadable) is not bool or (downloadable or authorization_ref is not None) and (
                not isinstance(authorization_ref, str) or not 3 <= len(authorization_ref.strip()) <= 300
                or any(ord(char) < 32 for char in authorization_ref)):
            raise ValueError('请登记本批次原件使用范围的确认记录。')
        if not isinstance(title, str) or not 2 <= len(title) <= 255 or not re.fullmatch(r'20\d{2}', cohort) or outcome not in ('理论研究','系统开发','研究＋系统'):
            raise ValueError('本科选文清单字段有误。')
        key = 'zh-degree-cohort-' + hashlib.sha256(title.encode()).hexdigest()[:12] + '-' + cohort + '-01'
        digest = hashlib.sha256((key + title + outcome).encode()).hexdigest()
        paper = {'school': '东华大学', 'degree': '本科', 'author': '', 'discipline': '', 'cohort': cohort,
                 'provenance': 'local_cohort', 'selection_status': '本地教学参考', 'outcome_hint': outcome, 'file_format': 'PDF'}
        row = dict(id=key, category='templates', kind='excellent_paper', kind_name='本科毕业论文与设计',
                   title=title, paper=paper, source='本科参考论文', version=cohort+'级', description=outcome,
                   filename='', file_type='题录', size=0, sha256=digest, created_at=datetime.now(timezone.utc).isoformat(),
                   shared=True, builtin=True, can_remove=False, content_index='catalog_only', validation='本地教学参考', detector_linked=False)
        with self.connect() as db:
            previous = db.execute('SELECT resource_json FROM reference_cohort_metadata WHERE id=?',(key,)).fetchone()
        if previous:
            row = json.loads(previous[0])
            if row['sha256'] != digest:
                raise ReferenceConflict('已有记录的选文信息不同，不覆盖。')
        elif any(''.join(x['title'].split()).casefold() == ''.join(title.split()).casefold() for x in self.curated_papers()):
            raise ReferenceConflict('知识库已收录同名论文，不重复导入。')
        return key, self._install_pdf(path, resource=row, cohort=True, cover_review=cover_review,
                                      notice_permissions=((authorization_ref or '本科选文·结构分析与确认后的模型参考').strip(), downloadable, True))

    def _install_pdf(self, path, *, resource=None, entry=None, publication=None, notice_permissions=None, cohort=False,
                     cover_review=None):
        path = Path(path).resolve()
        local_public = bool(notice_permissions and not notice_permissions[1]
                            and (resource or {}).get('paper', {}).get('provenance') == 'public_local_thesis')
        max_mb = MAX_CURATED_LOCAL_PDF_MB if local_public or cohort else 20
        if path.suffix.lower() != '.pdf' or not path.is_file() or not 0 < path.stat().st_size <= max_mb * 1024 * 1024:
            raise ValueError(f'请选择不超过{max_mb}MB的有效 PDF。')
        with path.open('rb') as stream:
            if not stream.read(1024).lstrip().startswith(b'%PDF-'):
                raise ValueError('文件不包含 PDF 文件头。')
        digest = file_hash(path)
        if cover_review is not None and (not cohort or cover_review.get('sha256') != digest
                or cover_review.get('title') != resource['title'] or not str(cover_review.get('cover_text') or '').strip()):
            raise ValueError('封面复核记录与本次 PDF 或题名不符。')
        if entry is not None:
            created = datetime.now(timezone.utc).isoformat()
            resource = (open_paper_resource({**entry, 'size': path.stat().st_size, 'sha256': digest, 'created_at': created}, publication)
                        if publication else paper_resource(entry, file_type='PDF', size=path.stat().st_size, digest=digest, created=created))
            for row in self.curated_papers(include_english=publication is not None):
                same_identity = row['title'] == entry['title'] and row['paper']['author'] == entry['author']
                if row['id'] == resource['id'] or same_identity:
                    if (row['id'] == resource['id'] and row['file_type'] == 'PDF' and same_identity
                            and row['sha256'] == digest and row['paper']['discipline'] == entry['discipline']):
                        candidate = self._pdf_path(digest)
                        if not candidate.is_file() or file_hash(candidate) != digest:
                            raise ReferenceConflict('PDF 原件不存在或与收录版本不一致。')
                        return False
                    raise ReferenceConflict('已存在同一论文或标识，不会重复收录或覆盖。')
        resource_id = resource['id']
        with self.connect() as db:
            existing = self._pdf_metadata(db, resource)
            prior_policy = db.execute('''SELECT authorization_ref, downloadable, model_excerpts
                                        FROM reference_notice_pdf_permissions WHERE document_id=?''', (resource_id,)).fetchone() if notice_permissions else None
        if existing:
            if existing['sha256'] != digest:
                raise ReferenceConflict('该条目已有不同的 PDF，不会自动替换。')
            if notice_permissions and (prior_policy is None or tuple(prior_policy) != notice_permissions):
                raise ReferenceConflict('该论文已登记其他使用范围，不会通过重复导入更改授权。')
            self.pdf_asset(resource_id)
            return False
        paper = resource['paper']
        anonymous = local_public and paper.get('anonymized') is True
        parser_options = {}
        if local_public:
            parser_options.update(max_text=MAX_CURATED_LOCAL_TEXT)
        if anonymous:
            parser_options.update(pdf_identity_label='题名与学校', pdf_identity_pages=4)
        if cohort:
            parser_options.update(cohort_title=resource['title'], max_text=MAX_CURATED_LOCAL_TEXT)
            if cover_review:
                parser_options.update(cohort_title=cover_review['cover_text'], cohort_cover_pages=1)
        parsed = parse_reference(path, pdf_identity=(resource['title'], paper['school'] if anonymous else paper['author']),
                                 max_chunks=MAX_CURATED_LOCAL_CHUNKS if local_public or cohort else MAX_LOCAL_PDF_CHUNKS,
                                 conference_pdf=publication is not None, **parser_options)
        if publication and len(parsed['headings']) < 4:
            raise ValueError('未能从公开论文提取足够的章节标题。')
        if notice_permissions and (len(parsed['headings']) < 3 or not any(
                (position := re.match(r'第([1-9]\d*)页第[1-9]\d*行', chunk['location'])) and int(position[1]) > 3
                and len(re.findall(r'[\u3400-\u9fff]', chunk['text'])) >= 40
                and reviewable_passage(chunk['section'] + ' · ' + chunk['location'])
                for chunk in parsed['chunks'])):
            raise ValueError('未能从原件提取足够的中文正文与章节，请提供可解析的完整学位论文。')
        if file_hash(path) != digest or (entry is None and not cohort and self.archive.resource(resource_id) != resource):
            raise ReferenceConflict('原件或目录在解析期间发生变化，未建立关联。')
        destination = self._pdf_path(digest)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT 1 FROM reference_documents WHERE id=?', (resource_id,)).fetchone() or db.execute(
                    'SELECT 1 FROM reference_pdf_sources WHERE document_id=? OR sha256=?', (resource_id, digest)).fetchone():
                raise ReferenceConflict('该论文或 PDF 已有索引，不会覆盖。')
            destination.parent.mkdir(parents=True, exist_ok=True)
            temporary = destination.with_name('copy-' + uuid4().hex + '.tmp')
            try:
                if not destination.exists():
                    copyfile(path, temporary)
                    if file_hash(temporary) != digest:
                        raise ReferenceConflict('复制后的 PDF 与验收版本不一致。')
                    temporary.replace(destination)
                if file_hash(destination) != digest:
                    raise ReferenceConflict('已归档的 PDF 文件校验失败。')
                db.execute('INSERT INTO reference_pdf_sources VALUES(?,?,?,?,?,?)', (resource_id,
                    resource['sha256'], digest, path.name, destination.stat().st_size, parsed['page_count']))
                self._write_document(db, resource_id, digest, parsed, resource['paper']['discipline'])
                if notice_permissions:
                    db.execute('INSERT INTO reference_notice_pdf_permissions VALUES(?,?,?,?,?)',
                               (resource_id, digest, *notice_permissions))
                if cohort:
                    db.execute('INSERT INTO reference_cohort_metadata VALUES(?,?)',
                               (resource_id, json.dumps(resource, ensure_ascii=False)))
                if entry is not None:
                    db.execute('INSERT INTO reference_pdf_catalog VALUES(?,?,?,?,?)', (resource_id, entry['title'],
                        entry['author'], entry['discipline'], resource['created_at']))
                if publication is not None:
                    db.execute('INSERT INTO reference_open_publication VALUES(?,?)',
                               (resource_id, json.dumps(publication, ensure_ascii=False)))
            finally:
                temporary.unlink(missing_ok=True)
        return True

    def states(self, resources):
        result = {}
        with self.connect() as db:
            for item in resources:
                if item.get('kind') != 'excellent_paper':
                    continue
                pdf = self._pdf_metadata(db, item)
                if item.get('paper') and pdf is None:
                    continue
                digest = pdf['sha256'] if pdf else item['sha256']
                row = db.execute('SELECT * FROM reference_documents WHERE id=? AND sha256=?', (item['id'], digest)).fetchone()
                if row:
                    vector = db.execute('SELECT model,dimension,count(*) AS count FROM reference_vectors WHERE document_id=? AND revision=? GROUP BY model,dimension', (item['id'], row['revision'])).fetchone()
                    result[item['id']] = {'index_status': 'paper_fulltext', 'paper_profile': json.loads(row['profile_json']),
                        'paper_revision': row['revision'], 'vector_status': 'ready' if vector else 'not_indexed',
                        'embedding_model': vector['model'] if vector else None,
                        'embedding_dimension': vector['dimension'] if vector else None}
                    if pdf:
                        result[item['id']]['reference_pdf'] = pdf
                        if item.get('file_type') == '题录':
                            result[item['id']].update(file_type='PDF', content_index='paper_fulltext')
        return result

    def outcome_queue(self):
        papers = self.curated_papers()
        suggestions = load_outcome_suggestions()
        result = []
        with self.connect() as db:
            for paper in papers:
                key = paper['id']
                pdf = self._pdf_metadata(db, paper)
                review = db.execute('''SELECT r.outcome_type,r.reviewed_at FROM reference_documents d
                    JOIN reference_outcome_reviews r ON r.document_id=d.id AND r.sha256=d.sha256 AND r.revision=d.revision
                    WHERE d.id=? AND d.sha256=?''', (key, pdf['sha256'])).fetchone() if pdf else None
                status = outcome_review_status(review) if pdf else 'catalog_only'
                suggestion = suggestions.get((key, pdf['sha256'])) if status in ('unreviewed', 'cleared') else None
                if suggestion:
                    ids = suggestion['evidence_ids']
                    slots = ','.join('?' for _ in ids)
                    chunks = db.execute('SELECT citation_id,section FROM reference_chunks WHERE document_id=? AND citation_id IN (' + slots + ')', (key, *ids))
                    suggestion = verify_outcome_suggestion(suggestion, chunks)
                result.append({'id': key, 'title': paper['title'], 'author': paper['paper']['author'],
                               'sha256': paper['sha256'], 'reference_pdf': pdf,
                               'status': status, 'has_suggestion': bool(suggestion),
                               'outcome_type': review['outcome_type'] if review else 'unspecified',
                               'reviewed_at': review['reviewed_at'] if review else None})
        return result

    def get(self, owner, resource_id, *, include_review_suggestion=False, expected=None):
        resource, _ = self.source(owner, resource_id, expected)
        archived = bool(resource.get('reference_pdf'))
        with self.connect() as db:
            row = db.execute('SELECT * FROM reference_documents WHERE id=? AND sha256=?', (resource_id, resource['sha256'])).fetchone()
            if row is None:
                return {'status': 'not_indexed', 'resource_id': resource_id, 'sha256': resource['sha256'], 'revision': 0, 'chunks': []}
            chunks = db.execute('SELECT citation_id,section,text FROM reference_chunks WHERE document_id=? ORDER BY ordinal', (resource_id,)).fetchall()
            review = db.execute('''SELECT outcome_type,reviewed_at FROM reference_outcome_reviews
                WHERE document_id=? AND sha256=? AND revision=?''', (resource_id, row['sha256'], row['revision'])).fetchone() if archived else None
        state = self.states([resource])[resource_id]
        result = {'status': 'ready', 'resource_id': resource_id, 'sha256': row['sha256'], 'revision': row['revision'],
                'profile': json.loads(row['profile_json']), 'headings': json.loads(row['headings_json']),
                'characters': row['characters'], 'updated_at': row['updated_at'],
                'chunks': [dict(chunk) for chunk in chunks], 'vector_status': state['vector_status'],
                'embedding_model': state['embedding_model']}
        if archived:
            status = outcome_review_status(review)
            result['outcome_review'] = {'status': status, 'reviewed_at': review['reviewed_at'] if review else None}
            if include_review_suggestion and status != 'confirmed' and result['profile']['outcome_type'] == 'unspecified':
                suggestion = verify_outcome_suggestion(load_outcome_suggestions().get((resource_id, row['sha256'])), chunks)
                if suggestion:
                    result['outcome_suggestion'] = suggestion
        return result

    def review_outcome(self, owner, reviewer_scope, resource_id, payload):
        if not isinstance(payload, dict) or set(payload) != {'sha256', 'revision', 'outcome_type', 'evidence_ids'}:
            raise ValueError('成果形式审核字段不正确。')
        digest, revision = payload['sha256'], payload['revision']
        if not isinstance(digest, str) or not re.fullmatch(r'[a-f0-9]{64}', digest) or type(revision) is not int or revision < 1:
            raise ValueError('请提供当前 PDF 版本和审核修订。')
        kind, ids = outcome_type(payload['outcome_type']), payload['evidence_ids']
        if (not isinstance(ids, list) or len(ids) > 4 or any(not isinstance(key, str) or not re.fullmatch(r'K[a-f0-9]{12}', key) for key in ids)
                or len(set(ids)) != len(ids) or bool(ids) != (kind != 'unspecified')):
            raise ValueError('确认标签需要选择一至四段原文；撤销标签不应提交依据。')
        resource, _ = self.source(owner, resource_id, digest)
        if not resource.get('reference_pdf'):
            raise ValueError('该入口仅审核知识库归档 PDF。')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            document = db.execute('SELECT revision,profile_json FROM reference_documents WHERE id=? AND sha256=?', (resource_id, digest)).fetchone()
            if document is None or document['revision'] != revision:
                raise ReferenceConflict('审核版本已变化，请刷新后重新核对。')
            eligible = {row['citation_id'] for row in db.execute('SELECT citation_id,section FROM reference_chunks WHERE document_id=?', (resource_id,))
                        if reviewable_passage(row['section'])}
            if not set(ids) <= eligible:
                raise ValueError('审核依据必须来自当前 PDF 的原文片段，不能只引用章节索引。')
            profile = json.loads(document['profile_json'])
            if profile['outcome_type'] == kind and profile['evidence_ids'] == ids:
                raise ValueError('成果形式和依据没有变化。')
            profile.update(outcome_type=kind, evidence_ids=ids)
            timestamp = datetime.now(timezone.utc).isoformat()
            db.execute('UPDATE reference_documents SET profile_json=?,revision=?,updated_at=? WHERE id=?',
                (json.dumps(profile, ensure_ascii=False), revision + 1, timestamp, resource_id))
            db.execute('INSERT INTO reference_outcome_reviews VALUES(?,?,?,?,?,?,?)',
                (resource_id, revision + 1, digest, reviewer_scope, kind, json.dumps(ids), timestamp))
            db.execute('DELETE FROM reference_vectors WHERE document_id=?', (resource_id,))
        return self.get(owner, resource_id, include_review_suggestion=True)

    def parse(self, owner, resource_id, expected):
        if not isinstance(expected, str) or not re.fullmatch(r'[a-f0-9]{64}', expected):
            raise ValueError('请提供当前资料版本。')
        resource, path = self.source(owner, resource_id, expected)
        if resource['owner'] != str(owner):
            raise PermissionError('只有上传者可建立或修改论文画像。')
        existing = self.get(owner, resource_id)
        if existing['status'] == 'ready':
            return existing
        parsed = parse_reference(path)
        self.source(owner, resource_id, expected)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT 1 FROM reference_documents WHERE id=?', (resource_id,)).fetchone():
                raise ReferenceConflict('资料已被其他请求解析，请重新读取。')
            self._write_document(db, resource_id, expected, parsed)
        return self.get(owner, resource_id)

    @staticmethod
    def _write_document(db, resource_id, digest, parsed, discipline=''):
        profile = {'discipline': discipline, 'research_question': '', 'methods': '', 'outcome_type': 'unspecified', 'evidence_ids': []}
        db.execute('INSERT INTO reference_documents VALUES(?,?,?,?,?,?,?)', (resource_id, digest, 1,
            json.dumps(profile, ensure_ascii=False), json.dumps(parsed['headings'], ensure_ascii=False),
            parsed['characters'], datetime.now(timezone.utc).isoformat()))
        for ordinal, block in enumerate(parsed['chunks']):
            section = (block['section'] + ' · ' + block['location'])[:200]
            key = citation_id(digest + ':paper:' + resource_id, section, block['text'])
            cursor = db.execute('INSERT INTO reference_chunks(document_id,ordinal,citation_id,section,text) VALUES(?,?,?,?,?)',
                (resource_id, ordinal, key, section, block['text']))
            db.execute('INSERT INTO reference_fts(rowid,section_terms,text_terms) VALUES(?,?,?)',
                (cursor.lastrowid, ' '.join(search_terms(section)), ' '.join(search_terms(block['text']))))
        if db.execute('SELECT 1 FROM reference_pdf_sources WHERE document_id=? AND sha256=?',(resource_id,digest)).fetchone():
            store_structure(db, resource_id, digest)

    def update(self, owner, resource_id, payload):
        if not isinstance(payload, dict) or set(payload) != {'sha256', 'revision', 'profile'}:
            raise ValueError('论文画像字段不正确。')
        if not isinstance(payload['sha256'], str) or not re.fullmatch(r'[a-f0-9]{64}', payload['sha256']):
            raise ValueError('请提供当前资料版本。')
        resource, _ = self.source(owner, resource_id, payload['sha256'])
        if resource['owner'] != str(owner):
            raise PermissionError('只有上传者可修改论文画像。')
        profile = payload['profile']
        if not isinstance(profile, dict) or set(profile) != {'discipline', 'research_question', 'methods', 'outcome_type', 'evidence_ids'}:
            raise ValueError('论文画像内容不正确。')
        for key, limit in (('discipline', 100), ('research_question', 500), ('methods', 500)):
            if not isinstance(profile[key], str) or len(profile[key]) > limit or '\x00' in profile[key]:
                raise ValueError('画像文字超出范围。')
        outcome_type(profile['outcome_type'])
        ids = profile['evidence_ids']
        if not isinstance(ids, list) or len(ids) > 4 or any(not isinstance(key, str) for key in ids) or len(set(ids)) != len(ids):
            raise ValueError('请选择最多四段原文作为画像依据。')
        if (profile['outcome_type'] != 'unspecified' or profile['research_question'].strip() or profile['methods'].strip()) and not ids:
            raise ValueError('成果形式和研究内容标注需要选择原文依据。')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT revision FROM reference_documents WHERE id=? AND sha256=?', (resource_id, resource['sha256'])).fetchone()
            if not row or type(payload['revision']) is not int or row['revision'] != payload['revision']:
                raise ReferenceConflict('画像版本已变化，请重新读取后确认。')
            known = {r[0] for r in db.execute('SELECT citation_id FROM reference_chunks WHERE document_id=?', (resource_id,))}
            if any(key not in known for key in ids):
                raise ValueError('画像依据不属于当前论文版本。')
            db.execute('UPDATE reference_documents SET profile_json=?,revision=revision+1,updated_at=? WHERE id=?',
                (json.dumps(profile, ensure_ascii=False), datetime.now(timezone.utc).isoformat(), resource_id))
            db.execute('DELETE FROM reference_vectors WHERE document_id=?', (resource_id,))
        return self.get(owner, resource_id)

    def evidence(self, resource, chunk):
        profile = resource.get('paper_profile') or {}
        scope = '参考论文，不是学校强制规范；成果形式（人工标注）：' + OUTCOME_LABELS.get(profile.get('outcome_type'), '尚未确定') + '；画像修订' + str(resource.get('paper_revision', 0))
        result = {'kind': 'paper_reference', 'resource_id': resource['id'], 'title': resource['title'],
            'source': resource['source'], 'version': resource['version'], 'sha256': resource['sha256'],
            'section': chunk['section'], 'citation_id': chunk['citation_id'], 'excerpt': chunk['text'],
            'content_kind': 'paper_reference', 'scope': scope,
            'version_status': 'reference', 'url': '/api/knowledge/citations/' + chunk['citation_id']}
        if resource.get('reference_pdf'):
            result['file_type'] = 'PDF'
        return result

    def excerpt(self, owner, key):
        with self.connect() as db:
            row = db.execute('SELECT * FROM reference_chunks WHERE citation_id=?', (key,)).fetchone()
        if row is None:
            raise ValueError('论文片段不存在。')
        resource, _ = self.source(owner, row['document_id'])
        detail = self.get(owner, row['document_id'])
        evidence = self.evidence({**resource, 'paper_profile': detail['profile'], 'paper_revision': detail['revision']}, row)
        if (resource.get('reference_pdf') or {}).get('downloadable') is False:
            evidence['downloadable'] = False
        return evidence

    def embedding_inputs(self, owner, resource_id):
        resource, _ = self.source(owner, resource_id)
        if resource.get('reference_pdf'):
            raise PermissionError('归档 PDF 仅供本地检索，不发送至模型服务。')
        detail = self.get(owner, resource_id)
        if detail['status'] != 'ready':
            raise ValueError('请先解析论文正文。')
        profile = detail['profile']
        card = '\n'.join([resource['title'], profile['discipline'], profile['research_question'], profile['methods'],
            OUTCOME_LABELS[profile['outcome_type']], *[h['title'] for h in detail['headings'][:30]],
            *[c['text'] for c in detail['chunks'] if '摘要' in c['section'] or 'Abstract' in c['section']][:2]])[:1800]
        segments = [{'citation_id': '__profile__', 'section': '论文画像与标题摘要', 'text': card}] + detail['chunks']
        fingerprint = hashlib.sha256(json.dumps([resource['sha256'], detail['revision'], segments], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        return detail, segments, fingerprint

    def save_vectors(self, owner, resource_id, revision, model, vectors, segments):
        current, current_segments, _ = self.embedding_inputs(owner, resource_id)
        if current['revision'] != revision or current_segments != segments or len(vectors) != len(segments):
            raise ReferenceConflict('资料或画像已变化，未保存过期向量。')
        normalized = [normalized_vector(v) for v in vectors]
        dimension = len(normalized[0])
        if any(len(v) != dimension for v in normalized):
            raise ValueError('Embedding dimension mismatch')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT revision FROM reference_documents WHERE id=?', (resource_id,)).fetchone()[0] != revision:
                raise ReferenceConflict('画像已变化，未保存过期向量。')
            db.execute('DELETE FROM reference_vectors WHERE document_id=?', (resource_id,))
            db.executemany('INSERT INTO reference_vectors VALUES(?,?,?,?,?,?)',
                [(resource_id, item['citation_id'], revision, model, dimension, vector.tobytes()) for item, vector in zip(segments, normalized)])

    def search(self, owner, fields, query_vector=None, *, archived_only=False, topic_axes=None):
        from services.knowledge_catalog import KnowledgeCatalog
        from services.writing_resource_matches import paper_topic_clues, supports_paper_topic, tokens
        resources = KnowledgeCatalog().writing_resources(owner, include_paper_state=False)
        visible = {item['id']: item for item in resources if item['kind'] == 'excellent_paper'
                   and (not archived_only or item.get('paper'))}
        axes = topic_axes if topic_axes is not None else (fields['title'], fields['direction'])
        query_terms = {term for axis in axes for term in tokens(axis)}
        if not query_terms:
            return []
        clues = [paper_topic_clues(axis) for axis in axes]

        def supports_topic(text):
            return any(supports_paper_topic(text, group) for group in clues)

        wanted = fields.get('outcome_type', 'unspecified')
        query = normalized_vector(query_vector['vector']) if query_vector else None
        hits = []
        with self.connect() as db:
            expression = ' OR '.join('"' + word.replace('"', '""') + '"' for word in sorted(query_terms)[:48])
            lexical_ids = {row[0] for row in db.execute('''SELECT c.document_id FROM reference_fts
                JOIN reference_chunks c ON c.id=reference_fts.rowid WHERE reference_fts MATCH ?''', (expression,))}
            documents = db.execute('SELECT * FROM reference_documents').fetchall()
            for document in documents:
                resource = visible.get(document['id'])
                if not resource:
                    continue
                profile = json.loads(document['profile_json'])
                card = ' '.join((resource['title'], profile['research_question'], profile['methods']))
                card_overlap = len(query_terms & set(tokens(card))) if supports_topic(card) else 0
                if query is None and document['id'] not in lexical_ids and not card_overlap:
                    continue
                try:
                    source, _ = self.source(owner, document['id'], document['sha256'])
                except (ValueError, OSError):
                    continue
                chunks = db.execute('SELECT citation_id,section,text FROM reference_chunks WHERE document_id=? ORDER BY ordinal', (document['id'],)).fetchall()
                ranked, vectors = [], {}
                if query is not None:
                    for v in db.execute('SELECT * FROM reference_vectors WHERE document_id=? AND revision=? AND model=? AND dimension=?',
                        (document['id'], document['revision'], query_vector['model'], len(query))):
                        vector = array('f'); vector.frombytes(v['vector'])
                        vectors[v['citation_id']] = math.fsum(a * b for a, b in zip(query, vector))
                for chunk in chunks:
                    outline = chunk['section'].startswith('章节标题索引')
                    direct = not outline and supports_topic(chunk['text'])
                    overlap = len(query_terms & set(tokens(chunk['section'] + ' ' + chunk['text']))) if not outline else 0
                    semantic = vectors.get(chunk['citation_id'], -1)
                    ranked.append((overlap, semantic, chunk, direct))
                ranked.sort(key=lambda item: (-item[0], -item[1], not item[3]))
                # Only anchored body passages can establish lexical relevance, even if broader overlap helps pick examples.
                overlap = max(card_overlap, next((r[0] for r in ranked if r[3]), 0))
                semantic = max(vectors.values(), default=-1)
                if not overlap and semantic < float(current_app.config.get('PAPER_SEMANTIC_MIN_SCORE', .4)):
                    continue
                outcome = profile['outcome_type']
                preference = 0 if wanted == 'unspecified' else 3 if outcome == wanted else 1 if outcome == 'hybrid' else 0
                basis = [r for r in ranked if r[2]['citation_id'] in profile['evidence_ids']]
                structures = [r for r in ranked if r[2]['section'].startswith('章节标题索引')]
                body = [r for r in ranked if not r[2]['section'].startswith('章节标题索引')]
                primary = (body or ranked)[:1]
                if source.get('reference_pdf'):
                    anchored = [r for r in body if r[3]] if primary and not primary[0][3] else []
                    selected = primary + basis[:1] + anchored[:1] + structures[:1] + ranked[:2]
                else:
                    selected = (basis[:1] or primary) + structures[:1] + primary + ranked[:2]
                unique = list({r[2]['citation_id']: r[2] for r in selected}.values())[:2]
                if source.get('reference_pdf'):
                    resource = {**resource, 'reference_pdf': source['reference_pdf']}
                hits.append({'resource': {**resource, 'paper_profile': profile, 'index_status': 'paper_fulltext'},
                    'excerpts': [self.evidence({**source, 'paper_profile': profile, 'paper_revision': document['revision']}, chunk) for chunk in unique],
                    'outcome_match': 'unspecified' if wanted == 'unspecified' or outcome == 'unspecified' else 'compatible' if preference else 'different',
                    'outcome_preference': preference,
                    'topic_overlap': overlap, 'semantic_score': max(-1, min(1, semantic)),
                    '_rank': (bool(overlap), semantic if query is not None else overlap + preference, preference)})
        return sorted(hits, key=lambda item: item['_rank'], reverse=True)[:8]
