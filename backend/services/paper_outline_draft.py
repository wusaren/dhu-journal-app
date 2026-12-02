"""One explicitly saved, version-bound writing outline per account."""

from datetime import datetime, timezone
import json

from services.paper_outline_refinement import prepare_outline_refinement
from services.writing_requirements import DraftConflict, WritingRequirements, revision


def _snapshot(owner_id, resource_id, selection, adopted, *, drop_ineligible=False):
    if not isinstance(resource_id, str) or not 1 <= len(resource_id) <= 150:
        raise ValueError('参考论文编号无效。')
    if not isinstance(adopted, list) or len(adopted) > 12:
        raise ValueError('选用建议格式无效或数量过多。')
    outline, _, payload = prepare_outline_refinement(owner_id, resource_id, selection)
    options = {(chapter, rule['goal'], citation_id) for chapter, actions in payload['actions'].items()
               for rule in actions.values() for citation_id in rule['source_ids']}
    keys, seen, eligible = ('chapter', 'text', 'citation_id'), set(), []
    for row in adopted:
        if not isinstance(row, dict) or set(row) != set(keys) or any(not isinstance(row[key], str) for key in keys):
            raise ValueError('只能保存有出处的写法建议，不保存原文摘录。')
        item = tuple(row[key] for key in keys)
        if item in seen or (item not in options and not drop_ineligible):
            raise ValueError('选用建议的内容或出处与当前提纲不一致。')
        seen.add(item)
        if item in options:
            eligible.append(row)
    return {'schema_version': 1, 'outline': outline, 'adopted': eligible}


class PaperOutlineDraft:
    def __init__(self):
        self.storage = WritingRequirements()
        with self.storage.connection() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS writing_outline_drafts (
                owner TEXT PRIMARY KEY, revision INTEGER NOT NULL, saved_at TEXT, snapshot_json TEXT)''')

    @staticmethod
    def _read(db, owner):
        return db.execute('SELECT revision,saved_at,snapshot_json FROM writing_outline_drafts WHERE owner=?', (owner,)).fetchone()

    @staticmethod
    def _meta(row):
        return {'revision': row['revision'], 'saved_at': row['saved_at']} if row else {'revision': 0, 'saved_at': None}

    def get(self, owner, owner_id, summary):
        with self.storage.connection() as db:
            row = self._read(db, owner)
        meta = self._meta(row)
        if summary:
            return meta
        if not meta['saved_at']:
            return {**meta, 'draft': None, 'unavailable': False}
        snapshot = json.loads(row['snapshot_json'])
        outline = snapshot['outline']
        selection = {'expected_sha256': outline['paper']['sha256'], 'subject': outline['subject'],
                     'outcome_type': outline['outcome_type'], 'citation_ids': [row['citation_id'] for row in outline['sources']]}
        try:
            current = _snapshot(owner_id, outline['paper']['resource_id'], selection, snapshot['adopted'], drop_ineligible=True)
            if current['outline'] == outline and current['schema_version'] == snapshot['schema_version']:
                result = {**meta, 'draft': current, 'unavailable': False}
                excluded = len(snapshot['adopted']) - len(current['adopted'])
                if excluded:
                    result['excluded_suggestions'] = excluded
                return result
        except (ValueError, FileNotFoundError):
            pass
        return {**meta, 'draft': None, 'unavailable': True}

    def put(self, owner, owner_id, body):
        if not isinstance(body, dict) or set(body) != {'revision', 'resource_id', 'selection', 'adopted'}:
            raise ValueError('请提交提纲版本、所选章节和选用建议。')
        expected = revision(body['revision'])
        snapshot = _snapshot(owner_id, body['resource_id'], body['selection'], body['adopted'])
        return self._write(owner, expected, datetime.now(timezone.utc).isoformat(), snapshot)

    def remove(self, owner, body):
        if not isinstance(body, dict) or set(body) != {'revision'}:
            raise ValueError('请提交已保存的提纲草稿版本。')
        return self._write(owner, revision(body['revision']), None, None)

    def _write(self, owner, expected, saved_at, snapshot):
        encoded = json.dumps(snapshot, ensure_ascii=False, separators=(',', ':')) if snapshot else None
        with self.storage.connection() as db:
            db.execute('PRAGMA secure_delete=ON')
            db.execute('BEGIN IMMEDIATE')
            if self._meta(self._read(db, owner))['revision'] != expected:
                raise DraftConflict()
            # Keep the revision on delete so a delayed save cannot restore a deleted draft.
            db.execute('''INSERT INTO writing_outline_drafts VALUES (?,?,?,?) ON CONFLICT(owner) DO UPDATE
                SET revision=excluded.revision,saved_at=excluded.saved_at,snapshot_json=excluded.snapshot_json''',
                       (owner, expected + 1, saved_at, encoded))
        return {'revision': expected + 1, 'saved_at': saved_at}
