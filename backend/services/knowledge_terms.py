"""Read-only, paginated views of locally imported corpus statistics and stopwords."""

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
from shutil import copy2
import sqlite3
import unicodedata
from uuid import uuid4


DEFAULT_ROOT = Path(__file__).resolve().parents[1] / 'instance' / 'term_knowledge'
SOURCE_LABEL = '领域语料资源'
def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def search_key(text):
    return unicodedata.normalize('NFKC', text).replace('_', '').casefold()


class TermKnowledge:
    def __init__(self, root=None):
        self.root = Path(root or DEFAULT_ROOT).resolve()
        self.database = self.root / 'index.sqlite3'

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.database.as_uri() + '?mode=ro', uri=True, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
        finally:
            connection.close()

    def resources(self):
        if not self.database.is_file():
            return []
        with self.connect() as database:
            resources = [json.loads(row[0]) for row in database.execute('SELECT metadata FROM resources ORDER BY id')]
        for resource in resources:
            if resource.get('source') == '用户提供的同门研究资源':
                resource['source'] = SOURCE_LABEL
        return resources

    def resource(self, resource_id):
        row = next((item for item in self.resources() if item['id'] == resource_id), None)
        if row is None:
            raise ValueError('词项资源不存在。')
        return row

    def asset(self, resource_id):
        row = self.resource(resource_id)
        path = (self.root / 'sources' / (row['sha256'] + Path(row['filename']).suffix.lower())).resolve()
        if not path.is_relative_to(self.root / 'sources') or not path.is_file() or file_hash(path) != row['sha256']:
            raise ValueError('词项资源原件不存在或校验失败。')
        return row, path

    def preview(self, resource_id, query='', offset=0, limit=25):
        row = self.resource(resource_id)
        if not isinstance(query, str) or len(query) > 100 or type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError('资源查询参数不正确。')
        query = query.strip()
        where, params = '', []
        if query:
            literal = search_key(query).replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
            if not literal:
                raise ValueError('请补充有效的查询词项。')
            where, params = " WHERE search_key LIKE ? ESCAPE '\\'", [literal + '%']
        table = 'terms' if resource_id == 'computer-science-idf' else 'stopwords'
        order = 'df DESC,term' if table == 'terms' and not query else ('term' if table == 'terms' else 'ordinal')
        with self.connect() as database:
            count = database.execute('SELECT COUNT(*) FROM ' + table + where, params).fetchone()[0] if query else row['entry_count']
            items = database.execute('SELECT * FROM ' + table + where + ' ORDER BY ' + order + ' LIMIT ? OFFSET ?',
                                     [*params, limit, offset]).fetchall()
        if table == 'terms':
            rows = [['词项（原文）', 'DF', 'IDF', '词项形式']] + [
                [item['term'], str(item['df']), str(item['idf']), '组合词项' if '_' in item['term'] else '单词项'] for item in items]
        else:
            rows = [['停用词（原文）']] + [[item['term']] for item in items]
        return {'resource': row, 'kind': 'table', 'rows': rows, 'truncated': False,
                'pagination': {'total': count, 'offset': offset, 'limit': limit, 'query': query, 'match_mode': 'prefix'}}


def install_term_resources(root, idf_path, stopwords_path, replace=False):
    """Explicit offline import; runtime requests never deserialize the large JSON."""
    root, idf_path, stopwords_path = Path(root).resolve(), Path(idf_path).resolve(), Path(stopwords_path).resolve()
    for path in (idf_path, stopwords_path):
        if not path.is_file() or not 0 < path.stat().st_size <= 256 * 1024 * 1024:
            raise ValueError('输入文件不存在、为空或超过256MB。')
    hashes = [file_hash(idf_path), file_hash(stopwords_path)]
    store = TermKnowledge(root)
    existing = {item['id']: item['sha256'] for item in store.resources()}
    incoming = dict(zip(('computer-science-idf', 'corpus-stopwords'), hashes))
    if existing and not replace:
        if existing == incoming:
            return {'changed': False, 'resources': store.resources()}
        raise ValueError('已存在其他版本的词项资源，请核对后使用 --replace；不会自动覆盖。')
    with idf_path.open(encoding='utf-8-sig') as source:
        values = json.load(source)
    if not isinstance(values, dict) or not values:
        raise ValueError('IDF文件必须是非空的词项到DF/IDF的映射。')
    for term, value in values.items():
        if not isinstance(term, str) or not term or len(term) > 2000 or not isinstance(value, dict) or set(value) != {'df', 'idf'}:
            raise ValueError('IDF条目结构不正确。')
        df, idf = value['df'], value['idf']
        if type(df) is not int or df < 1 or df > 2 ** 63 - 1 or type(idf) not in (int, float) or not math.isfinite(idf) or idf < 0:
            raise ValueError('DF必须为正整数，IDF必须为非负有限数值。')
    with stopwords_path.open(encoding='utf-8-sig') as source:
        stops = list(dict.fromkeys(line.strip() for line in source if line.strip()))
    if not stops or any(len(term) > 2000 for term in stops):
        raise ValueError('停用词资源为空或词项过长。')
    created = datetime.now(timezone.utc).isoformat()
    resources = []
    for number, (path, title, kind, label, count, description) in enumerate([
        (idf_path, '计算机领域词项统计资源', 'corpus_statistics', '词项DF/IDF统计', len(values),
         '计算机领域语料的词项与组合词项统计，保留原始DF/IDF数值；不包含术语释义。'),
        (stopwords_path, '中英文停用词资源', 'stopwords', '停用词表', len(stops),
         '用于文本预处理的中英文词项与符号过滤表。'),
    ]):
        resources.append({'id': ('computer-science-idf', 'corpus-stopwords')[number], 'category': 'terms',
            'kind': kind, 'kind_name': label, 'title': title, 'source': SOURCE_LABEL,
            'version': '文件快照 ' + hashes[number][:12], 'description': description,
            'filename': path.name, 'size': path.stat().st_size, 'sha256': hashes[number],
            'created_at': created, 'file_type': path.suffix[1:].upper(), 'entry_count': count,
            'shared': True, 'builtin': True, 'can_remove': False, 'content_index': 'local_table',
            'validation': '语料统计资源，非规范术语标准' if number == 0 else '文本预处理资源',
            'detector_linked': False})
    root.mkdir(parents=True, exist_ok=True)
    temporary = root / ('import-' + uuid4().hex + '.sqlite3')
    try:
        with closing(sqlite3.connect(str(temporary))) as database, database:
            database.executescript('''CREATE TABLE resources(id TEXT PRIMARY KEY,metadata TEXT NOT NULL);
                CREATE TABLE terms(term TEXT PRIMARY KEY,search_key TEXT NOT NULL,df INTEGER NOT NULL,idf REAL NOT NULL);
                CREATE TABLE stopwords(ordinal INTEGER PRIMARY KEY,term TEXT UNIQUE NOT NULL,search_key TEXT NOT NULL);''')
            database.executemany('INSERT INTO terms VALUES(?,?,?,?)',
                ((term, search_key(term), value['df'], value['idf']) for term, value in values.items()))
            database.executemany('INSERT INTO stopwords VALUES(?,?,?)',
                ((index, term, search_key(term)) for index, term in enumerate(stops)))
            database.executemany('INSERT INTO resources VALUES(?,?)',
                ((row['id'], json.dumps(row, ensure_ascii=False)) for row in resources))
            database.executescript('''CREATE INDEX terms_search ON terms(search_key COLLATE NOCASE);
                CREATE INDEX terms_frequency ON terms(df DESC,term);
                CREATE INDEX stops_search ON stopwords(search_key COLLATE NOCASE);''')
        for path, digest in zip((idf_path, stopwords_path), hashes):
            if file_hash(path) != digest:
                raise ValueError('导入期间源文件发生变化，已停止替换。')
            destination = root / 'sources' / (digest + path.suffix.lower())
            destination.parent.mkdir(exist_ok=True)
            if not destination.exists():
                copy2(path, destination)
            if file_hash(destination) != digest:
                raise ValueError('资源副本校验失败。')
        if store.database.exists():
            copy2(store.database, root / ('index-before-' + uuid4().hex + '.sqlite3'))
        os.replace(temporary, store.database)
    finally:
        temporary.unlink(missing_ok=True)
    return {'changed': True, 'resources': resources}
