"""Read-only local thesis originals and public bibliographic metadata, not a text index."""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from shutil import copy2
from uuid import uuid4

from services.knowledge_terms import file_hash


DEFAULT_ROOT = Path(__file__).resolve().parents[1] / 'instance' / 'excellent_papers'
NOTICE_URL = 'https://gs.dhu.edu.cn/2026/0602/c9705a376791/page.htm'
OPEN_LICENSE_URL = 'https://creativecommons.org/licenses/by/4.0/'
ACL_SOURCE = 'https://aclanthology.org/'
OPEN_PAPER_ID = re.compile(r'open-cs-(2025\.(?:acl-(?:long|industry)|emnlp-main)\.[1-9]\d*)')
DEGREE_NOTICE_ID = re.compile(r'zh-degree-[a-z][a-z0-9-]{0,24}-\d{4}-\d{2,3}')
DEGREE_NOTICES = Path(__file__).resolve().parents[1] / 'configs' / 'chinese_degree_notices.json'
DEGREE_KIND_NAMES = {'本科': '本科毕业设计（论文）', '硕士': '硕士学位论文'}


def is_archived_reference(resource_id):
    return (resource_id.startswith('dhu-master-2025-') or OPEN_PAPER_ID.fullmatch(resource_id) is not None
            or DEGREE_NOTICE_ID.fullmatch(resource_id) is not None)


def degree_notice_resources():
    resources = []
    for notice in json.loads(DEGREE_NOTICES.read_text(encoding='utf-8')):
        degree = notice['degree']
        for position, (author, discipline, title) in enumerate(notice['entries'], 1):
            key = f"zh-degree-{notice['key']}-{position:02d}"
            paper = {'author': author, 'discipline': discipline, 'school': notice['school'], 'degree': degree,
                     'selection_title': notice['title'], 'selection_year': notice['year'], 'selection_status': notice['status'],
                     'notice_date': notice['date'], 'selection_url': notice['url'], 'file_format': '仅题录'}
            fingerprint = hashlib.sha256(json.dumps([key, title, paper], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
            resources.append({'id': key, 'category': 'templates', 'kind': 'excellent_paper', 'kind_name': DEGREE_KIND_NAMES[degree],
                              'title': title, 'source': notice['school'] + ' · ' + degree, 'version': str(notice['year']),
                              'description': ' · '.join((author, discipline, notice['status'])),
                              'filename': '', 'file_type': '题录', 'sha256': fingerprint, 'size': 0, 'shared': True,
                              'created_at': notice['date'] + 'T00:00:00+08:00', 'builtin': True, 'can_remove': False,
                              'content_index': 'catalog_only', 'validation': notice['status'],
                              'detector_linked': False, 'paper': paper})
    return resources


def open_paper_entry(entry):
    resource_id = entry.get('id') if isinstance(entry, dict) else None
    match = OPEN_PAPER_ID.fullmatch(resource_id) if isinstance(resource_id, str) else None
    if not match or any(not isinstance(entry.get(k), str) or not 1 <= len(entry[k].strip()) <= cap
                        for k, cap in (('title', 200), ('author', 150), ('discipline', 100), ('venue', 80))):
        raise ValueError('开放论文条目信息不完整。')
    key = match[1]
    authors = entry.get('authors')
    if (not isinstance(authors, list) or not 1 <= len(authors) <= 80 or authors[0] != entry['author']
            or any(not isinstance(name, str) or not 1 <= len(name.strip()) <= 150 for name in authors)
            or entry.get('year') != 2025 or entry.get('publication_type') != 'conference'
            or entry.get('source_url') != ACL_SOURCE + key + '/'
            or entry.get('pdf_url') != ACL_SOURCE + key + '.pdf'
            or entry.get('filename') != key + '.pdf' or entry.get('license') != 'CC BY 4.0'
            or entry.get('license_url') != OPEN_LICENSE_URL or entry.get('license_policy_url') != ACL_SOURCE + 'faq/copyright/'):
        raise ValueError('开放论文条目缺少可核验的出版来源或许可。')
    return {k: entry[k] for k in ('author', 'authors', 'discipline', 'venue', 'year', 'publication_type',
            'source_url', 'pdf_url', 'license', 'license_url', 'license_policy_url')}


def open_paper_resource(row, publication):
    return {'id': row['id'], 'category': 'templates', 'kind': 'excellent_paper',
            'kind_name': '公开学术论文', 'title': row['title'], 'source': publication['venue'],
            'version': str(publication['year']), 'description': ' · '.join((publication['author'], publication['discipline'], publication['venue'])),
            'filename': row['filename'], 'file_type': 'PDF', 'size': row['size'], 'sha256': row['sha256'],
            'created_at': row['created_at'], 'shared': True, 'builtin': True, 'can_remove': False,
            'content_index': 'paper_fulltext', 'detector_linked': False, 'validation': '正式会议论文 · 开放许可',
            'paper': {**publication, 'file_format': 'PDF'}}


class PaperResources:
    def __init__(self, root=None):
        self.root = Path(root or DEFAULT_ROOT).resolve()
        self.manifest = self.root / 'resources.json'

    def resources(self):
        rows = json.loads(self.manifest.read_text(encoding='utf-8'))['resources'] if self.manifest.is_file() else []
        return rows + (degree_notice_resources() if self.root == DEFAULT_ROOT.resolve() else [])

    def fulltext_required_degrees(self):
        path = self.root / 'catalog_visibility.json'
        try:
            policy = json.loads(path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return set()
        degrees = policy.get('require_fulltext_for_degrees') if isinstance(policy, dict) else None
        if not isinstance(degrees, list) or not all(isinstance(degree, str) and degree in DEGREE_KIND_NAMES for degree in degrees):
            raise ValueError('论文题录展示配置不正确。')
        return set(degrees)

    def resource(self, resource_id):
        row = next((item for item in self.resources() if item['id'] == resource_id), None)
        if row is None:
            raise ValueError('论文资料不存在。')
        return row

    def asset(self, resource_id):
        row = self.resource(resource_id)
        if row['file_type'] != 'CAJ':
            raise ValueError('本条仅收录书目信息，没有本地原件。')
        folder = (self.root / 'sources').resolve()
        path = (folder / (row['sha256'] + '.caj')).resolve()
        if not folder.is_relative_to(self.root) or not path.is_relative_to(folder) or not path.is_file() or file_hash(path) != row['sha256']:
            raise ValueError('论文原件不存在或校验失败。')
        return row, path

    def preview(self, resource_id):
        return {'resource': self.resource(resource_id), 'kind': 'paper', 'text': '', 'truncated': False}


def validate_paper_entry(entry):
    required = ('id', 'filename', 'title', 'author', 'discipline')
    if not isinstance(entry, dict) or any(not isinstance(entry.get(key), str) or not entry[key].strip()
                                        or len(entry[key]) > 255 for key in required):
        raise ValueError('论文清单缺少有效的标识、文件名、标题、作者或专业。')
    if not re.fullmatch(r'dhu-master-2025-[a-z0-9-]+', entry['id']):
        raise ValueError('论文标识不正确。')


def paper_resource(entry, *, file_type, size, digest, created):
    return {'id': entry['id'], 'category': 'templates', 'kind': 'excellent_paper',
        'kind_name': '专业优秀论文', 'title': entry['title'], 'source': '东华大学硕士学位论文',
        'version': '2025年度', 'description': entry['author'] + ' · ' + entry['discipline'] + ' · 硕士学位论文',
        'filename': entry['filename'], 'file_type': file_type, 'size': size, 'sha256': digest,
        'created_at': created, 'shared': True, 'builtin': True, 'can_remove': False,
        'content_index': 'catalog_only' if file_type == 'CAJ' else 'paper_fulltext',
        'validation': '校优秀硕士学位论文公示名单收录', 'detector_linked': False,
        'paper': {'author': entry['author'], 'school': '东华大学', 'college': '信智学院',
                  'discipline': entry['discipline'], 'degree': '硕士', 'selection_year': 2025,
                  'selection_status': '公示名单收录', 'selection_title': '2025年度校优秀硕士学位论文公示名单',
                  'selection_url': NOTICE_URL, 'notice_date': '2026-06-02',
                  'file_format': 'KDH 2.00 / CAJ' if file_type == 'CAJ' else 'PDF'}}


def install_paper_resources(root, source_dir, entries, replace=False):
    """Explicit local CAJ archiving; never decrypts, uploads or infers thesis contents."""
    store, source_dir = PaperResources(root), Path(source_dir).resolve()
    if not isinstance(entries, list) or not 1 <= len(entries) <= 100:
        raise ValueError('论文清单必须包含1至100条资料。')
    created, resources, paths, ids = datetime.now(timezone.utc).isoformat(), [], [], set()
    for entry in entries:
        validate_paper_entry(entry)
        if entry['id'] in ids:
            raise ValueError('论文标识重复。')
        ids.add(entry['id'])
        filename = entry['filename']
        path = (source_dir / filename).resolve()
        if '/' in filename or '\\' in filename or not path.is_relative_to(source_dir) or path.suffix.lower() != '.caj':
            raise ValueError('论文文件名必须是来源目录内的CAJ文件。')
        if not path.is_file() or not 0 < path.stat().st_size <= 100 * 1024 * 1024:
            raise ValueError('论文文件不存在、为空或超过100MB：' + filename)
        with path.open('rb') as stream:
            if not stream.read(16).startswith(b'KDH '):
                raise ValueError('当前归档器仅接收已识别的KDH格式CAJ原件：' + filename)
        digest = file_hash(path)
        resources.append(paper_resource(entry, file_type='CAJ', size=path.stat().st_size, digest=digest, created=created))
        paths.append(path)
    existing = store.resources()
    if existing:
        incoming = [{k: v for k, v in item.items() if k != 'created_at'} for item in resources]
        old = [{k: v for k, v in item.items() if k != 'created_at'} for item in existing]
        if old == incoming:
            for row in existing:
                store.asset(row['id'])
            return {'changed': False, 'resources': existing}
        if not replace:
            raise ValueError('已有不同版本的论文资料，请核对后使用 --replace；不会自动覆盖。')
    folder = store.root / 'sources'
    folder.mkdir(parents=True, exist_ok=True)
    for path, row in zip(paths, resources):
        destination = folder / (row['sha256'] + '.caj')
        if not destination.exists():
            temporary = folder / ('copy-' + uuid4().hex + '.tmp')
            try:
                copy2(path, temporary)
                if file_hash(temporary) != row['sha256']:
                    raise ValueError('论文原件在复制期间发生变化：' + path.name)
                os.replace(temporary, destination)
            finally:
                temporary.unlink(missing_ok=True)
        if file_hash(destination) != row['sha256'] or file_hash(path) != row['sha256']:
            raise ValueError('论文原件或副本校验失败：' + path.name)
    temporary = store.root / ('manifest-' + uuid4().hex + '.json')
    try:
        temporary.write_text(json.dumps({'resources': resources}, ensure_ascii=False, indent=2), encoding='utf-8')
        if store.manifest.exists():
            copy2(store.manifest, store.root / ('resources-before-' + uuid4().hex + '.json'))
        os.replace(temporary, store.manifest)
    finally:
        temporary.unlink(missing_ok=True)
    return {'changed': True, 'resources': resources}
