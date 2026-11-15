"""Read-only local thesis originals and public bibliographic metadata, not a text index."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
from shutil import copy2
from uuid import uuid4

from services.knowledge_terms import file_hash


DEFAULT_ROOT = Path(__file__).resolve().parents[1] / 'instance' / 'excellent_papers'
NOTICE_URL = 'https://gs.dhu.edu.cn/2026/0602/c9705a376791/page.htm'


class PaperResources:
    def __init__(self, root=None):
        self.root = Path(root or DEFAULT_ROOT).resolve()
        self.manifest = self.root / 'resources.json'

    def resources(self):
        if not self.manifest.is_file():
            return []
        return json.loads(self.manifest.read_text(encoding='utf-8'))['resources']

    def resource(self, resource_id):
        row = next((item for item in self.resources() if item['id'] == resource_id), None)
        if row is None:
            raise ValueError('论文资料不存在。')
        return row

    def asset(self, resource_id):
        row = self.resource(resource_id)
        folder = (self.root / 'sources').resolve()
        path = (folder / (row['sha256'] + '.caj')).resolve()
        if not folder.is_relative_to(self.root) or not path.is_relative_to(folder) or not path.is_file() or file_hash(path) != row['sha256']:
            raise ValueError('论文原件不存在或校验失败。')
        return row, path

    def preview(self, resource_id):
        return {'resource': self.resource(resource_id), 'kind': 'paper', 'text': '', 'truncated': False}


def install_paper_resources(root, source_dir, entries, replace=False):
    """Explicit local CAJ archiving; never decrypts, uploads or infers thesis contents."""
    store, source_dir = PaperResources(root), Path(source_dir).resolve()
    if not isinstance(entries, list) or not 1 <= len(entries) <= 100:
        raise ValueError('论文清单必须包含1至100条资料。')
    created, resources, paths, ids = datetime.now(timezone.utc).isoformat(), [], [], set()
    for entry in entries:
        required = ('id', 'filename', 'title', 'author', 'discipline')
        if not isinstance(entry, dict) or any(not isinstance(entry.get(key), str) or not entry[key].strip()
                                            or len(entry[key]) > 255 for key in required):
            raise ValueError('论文清单缺少有效的标识、文件名、标题、作者或专业。')
        if not re.fullmatch(r'dhu-master-2025-[a-z0-9-]+', entry['id']) or entry['id'] in ids:
            raise ValueError('论文标识不正确或重复。')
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
        resources.append({'id': entry['id'], 'category': 'templates', 'kind': 'excellent_paper',
            'kind_name': '专业优秀论文', 'title': entry['title'], 'source': '东华大学硕士学位论文',
            'version': '2025年度', 'description': entry['author'] + ' · ' + entry['discipline'] + ' · 硕士学位论文',
            'filename': filename, 'file_type': 'CAJ', 'size': path.stat().st_size, 'sha256': digest,
            'created_at': created, 'shared': True, 'builtin': True, 'can_remove': False,
            'content_index': 'catalog_only', 'validation': '校优秀硕士学位论文公示名单收录',
            'detector_linked': False,
            'paper': {'author': entry['author'], 'school': '东华大学', 'college': '信智学院',
                      'discipline': entry['discipline'], 'degree': '硕士', 'selection_year': 2025,
                      'selection_status': '公示名单收录', 'selection_title': '2025年度校优秀硕士学位论文公示名单',
                      'selection_url': NOTICE_URL, 'notice_date': '2026-06-02', 'file_format': 'KDH 2.00 / CAJ'}})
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
