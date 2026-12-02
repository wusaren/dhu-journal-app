"""Submit a PDF once; recover only from the saved local or MinerU task."""

import hashlib
import json
from pathlib import Path
import re
from uuid import uuid4

from flask import current_app

from agent.batch_worker_lock import acquire_worker, worker_lock_path
from agent.work_store import WorkStore


_FIELDS = ('title', 'authors', 'abstract', 'keywords', 'doi')
_ACTIVE = {'starting', 'running'}
_RECOVERY = _ACTIVE | {'submission_unknown', 'recovery_required', 'failed'}


def _export_path(work):
    return Path(work['files'][0]['path']).parent / 'extracted.json'


def _saved_metadata(work):
    try:
        path = _export_path(work)
        if path.is_symlink() or not path.is_file():
            return None
        rows = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(rows, list) and rows and all(isinstance(row, dict) and row and set(row) <= set(_FIELDS) for row in rows):
            return rows
    except (OSError, ValueError):
        pass
    return None


def _can_recover(store, work):
    if not work['consent'] or work['state'] not in _RECOVERY:
        return False
    return bool(_saved_metadata(work) or (work['state'] != 'failed' and store.pdf_remote(work['id'], work['owner'])))


def pdf_status(store, work, public):
    if work['state'] not in _RECOVERY:
        return public
    if work['state'] in _ACTIVE:
        path = worker_lock_path(store, work['id'], kind='pdf')
        try:
            lease = acquire_worker(path)
            if lease:
                with lease:
                    work = store.get(work['id'], work['owner'])
                    public = store.public(work['id'], work['owner'])
            elif path.exists():
                return public
        except OSError:
            return public
    recoverable = _can_recover(store, work)
    if work['state'] in _ACTIVE:
        public['status'] = 'recovery_required' if recoverable else 'submission_unknown'
    if public['status'] in {'recovery_required', 'submission_unknown', 'failed'}:
        public['can_recover_pdf'] = recoverable
        if public['status'] == 'submission_unknown' and not public['result']:
            public['result'] = {'message': '没有可核对的原提取编号，未重新上传。'}
    return public


def launch_pdf_worker(store, owner, token, *, recover=False):
    work = store.get(token, owner)
    if work['kind'] != 'pdf_extract' or not work['consent']:
        raise ValueError('只能处理已授权的 PDF 附件。')
    if recover and not _can_recover(store, work):
        raise ValueError('没有可安全查询的原提取任务或已保存结果，不会重新上传。')
    path = worker_lock_path(store, token, kind='pdf')
    try:
        lease = acquire_worker(path, create=True)
    except OSError as exc:
        raise ValueError('暂时无法登记 PDF 任务，请查看后端日志。') from exc
    if not lease:
        raise ValueError('原提取任务仍在处理中，请查看进度。')
    with lease:
        work = store.get(token, owner)
        if (recover and not _can_recover(store, work)) or (not recover and work['state'] != 'starting'):
            raise ValueError('PDF 任务状态已变化，请查看最新进度。')
        store.update(token, owner, 'running')
        lease.start(_run_pdf, current_app._get_current_object(), str(owner), token, recover)


def _complete(store, work, metadata):
    token = work['id']
    store.update(token, work['owner'], 'completed', {'metadata': metadata, 'needs_review': True,
        'artifacts': [{'label': '论文信息 JSON', 'url': f'/api/agent/jobs/{token}/metadata'}]})


def _record_recovery(store, work, message):
    state = 'recovery_required' if _can_recover(store, work) else 'submission_unknown'
    store.update(work['id'], work['owner'], state, {'message': message})


def _content_path(folder, path):
    if not path:
        return None
    resolved = Path(path).resolve()
    return resolved if resolved.is_relative_to(folder.resolve()) and resolved.is_file() else None


def _collect_content(store, work, folder, pdf_path, recover):
    from services.mineru_service import MinerUService

    owner, token = work['owner'], work['id']
    remote = store.pdf_remote(token, owner)
    if recover and remote and remote['content_list']:
        content = _content_path(folder, folder / remote['content_list'])
        if content:
            return content

    service = MinerUService()
    if not service.enabled or not service.token:
        if recover:
            _record_recovery(store, work, '原任务已保留，请检查 MinerU 配置后再查询。')
        else:
            store.update(token, owner, 'failed', {'message': 'MinerU 未配置，本次未上传 PDF。'})
        return None
    service.output_dir = str(folder)
    service_id = hashlib.sha256(service.base_url.rstrip('/').encode('utf-8')).hexdigest()
    if not recover:
        if remote:
            raise ValueError('A remote task was already allocated for this PDF.')
        allocation = service.apply_upload_url(pdf_path.name, token, **service.get_default_params())
        remote_id, upload_url = allocation.get('batch_id'), allocation.get('upload_url')
        if not allocation.get('success') or not isinstance(remote_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', remote_id):
            _record_recovery(store, work, '未取得可核对的原提取编号，未再次提交。')
            return None
        store.bind_pdf_remote(token, owner, remote_id, service_id)
        if not upload_url or not service.upload_file(upload_url, str(pdf_path)).get('success'):
            _record_recovery(store, work, 'PDF 上传结果未确认，可查询原提取任务，不会再次上传。')
            return None
    elif remote and remote['service_id'] == service_id:
        remote_id = remote['remote_id']
    else:
        _record_recovery(store, work, '当前 MinerU 服务与原任务不一致，未向其他服务查询。')
        return None

    status = service.wait_for_completion(remote_id, data_id=token, single_poll=recover)
    state = status.get('state')
    if state == 'failed':
        store.update(token, owner, 'failed', {'message': '原 MinerU 任务已明确失败，未重新上传 PDF。'})
        return None
    if not status.get('success') or state != 'done' or status.get('data_id') != token or not status.get('zip_url'):
        message = {
            'pending': '原任务正在排队，可以稍后再次查询。',
            'running': '原任务仍在解析，可以稍后再次查询。',
            'converting': '原任务正在转换，可以稍后再次查询。',
            'waiting-file': '原任务尚未确认收到 PDF，不会再次上传。',
        }.get(state, '暂未取得可核对的提取结果，可以稍后查询原任务。')
        _record_recovery(store, work, message)
        return None
    result = service.download_and_extract(status['zip_url'], remote_id, data_id=token)
    content = _content_path(folder, result.get('content_list_json_path')) if result.get('success') else None
    if not content:
        _record_recovery(store, work, '原任务结果暂时无法下载或读取，可以稍后再次查询。')
        return None
    store.save_pdf_content(token, owner, str(content.relative_to(folder.resolve())))
    return content


def _run_pdf(app, owner, token, recover):
    with app.app_context():
        store = WorkStore()
        work = store.get(token, owner)
        try:
            if recover:
                saved = _saved_metadata(work)
                if saved:
                    _complete(store, work, saved)
                    return
            pdf_path = Path(work['files'][0]['path'])
            folder = pdf_path.parent / 'mineru'
            path = _collect_content(store, work, folder, pdf_path, recover)
            if not path:
                return

            from services.pdf_parser import parse_pdf_from_mineru_json, load_content_list_json, extract_paper_info_from_json
            records = parse_pdf_from_mineru_json(str(path), str(pdf_path), None, str(folder))
            if not records:
                pages = load_content_list_json(str(path))
                if not pages:
                    raise ValueError('MinerU content list is empty.')
                records = [extract_paper_info_from_json(pages, min(pages), max(pages), str(folder))]
            metadata = [{key: record.get(key) for key in _FIELDS} for record in records]
            export = _export_path(work)
            temp = export.with_name(uuid4().hex + '.tmp')
            try:
                temp.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding='utf-8')
                temp.replace(export)
            finally:
                temp.unlink(missing_ok=True)
            _complete(store, work, metadata)
        except Exception:
            app.logger.exception('Agent PDF extraction did not finish: job=%s', token)
            _record_recovery(store, work, '提取未完整结束；不会重新上传原 PDF。')
