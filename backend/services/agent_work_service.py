"""Async format batches and explicit-consent MinerU jobs for the dynamic Agent."""

from datetime import datetime
from pathlib import Path
import threading
from uuid import uuid4

from flask import current_app
from werkzeug.utils import secure_filename
from agent.batch_worker_lock import acquire_worker, worker_lock_path
from agent.work_store import WorkStore

BACKEND = Path(__file__).resolve().parents[1]
_LAUNCH_LOCK = threading.Lock()


def stage_uploads(owner, files, consent=False):
    if not 1 <= len(files) <= 20:
        raise ValueError('一次请选择1至20份文件。')
    names = [f.filename or '' for f in files]
    kind = 'pdf_extract' if len(files) == 1 and names[0].lower().endswith('.pdf') else 'batch_format'
    if kind == 'batch_format' and any(not n.lower().endswith('.docx') for n in names):
        raise ValueError('批量格式检测只接收.docx；PDF提取请单独上传一份PDF。')
    folder = Path(current_app.config.get('AGENT_WORK_FOLDER', BACKEND / 'uploads/agent_work')) / str(owner) / uuid4().hex
    folder.mkdir(parents=True)
    saved = []
    try:
        for i, file in enumerate(files):
            path = folder / (str(i) + '_' + (secure_filename(file.filename) or ('paper.pdf' if kind == 'pdf_extract' else 'paper.docx')))
            with path.open('wb') as output:
                total = 0
                while True:
                    chunk = file.stream.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > 30 * 1024 * 1024:
                        raise ValueError('每份文件最大30MB。')
                    output.write(chunk)
            if kind == 'pdf_extract' and not path.read_bytes()[:1024].lstrip().startswith(b'%PDF-'):
                raise ValueError('上传的文件不是有效PDF。')
            if kind == 'batch_format':
                from zipfile import ZipFile, BadZipFile
                try:
                    with ZipFile(path) as package:
                        if 'word/document.xml' not in package.namelist() or sum(z.file_size for z in package.infolist()) > 100 * 1024 * 1024:
                            raise ValueError('Word文件结构不正确或解压后超过100MB。')
                except BadZipFile as exc:
                    raise ValueError('上传的文件不是有效.docx。') from exc
            saved.append({'path': str(path.resolve()), 'name': file.filename})
        work = WorkStore().stage(owner, kind, saved, consent)
        return WorkStore().public(work['id'], owner)
    except Exception:
        for file in folder.iterdir():
            file.unlink()
        folder.rmdir()
        raise


def start_work(owner, token):
    store = WorkStore()
    work = store.get(token, owner)
    if work['kind'] == 'pdf_extract' and not work['consent']:
        raise ValueError('请先勾选允许将PDF交给已配置的MinerU服务处理。')
    with _LAUNCH_LOCK:
        if not store.claim(token, owner):
            existing = get_work(owner, token)
            if existing['kind'] == 'batch_format' and not existing['batch_id']:
                return {'success': False, 'status': 'in_progress',
                        'message': '该批次已提交过，启动状态待确认；不会再次提交。'}
            return {'success': True, 'data': existing}
        try:
            if work['kind'] == 'batch_format':
                from services.batch_check_service import BatchCheckService
                files = [{'path': f['path'], 'filename': f['name'], 'student_id': str(i), 'student_name': '论文'}
                         for i, f in enumerate(work['files'], 1)]
                lease = _worker_lease(store, token, create=True)
                if not lease:
                    raise ValueError('该批次已被其他请求占用。')
                with lease:
                    result = BatchCheckService().start_batch_check_from_files(files, str(Path(files[0]['path']).parent),
                                                                               operator_id=int(owner), launch_worker=lease.start)
                if not result.get('success'):
                    raise ValueError(result.get('message', '批次创建失败。'))
                store.update(token, owner, 'running', batch_id=result['batch_id'])
            else:
                from services.agent_pdf_work_service import launch_pdf_worker
                launch_pdf_worker(store, owner, token)
        except Exception:
            if work['kind'] != 'batch_format':
                store.update(token, owner, 'failed', {'message': '任务启动失败，请查看后端日志。'})
            raise
    return {'success': True, 'data': get_work(owner, token)}


def _worker_lease(store, token, *, create=False):
    try:
        return acquire_worker(worker_lock_path(store, token), create=create)
    except OSError:
        current_app.logger.exception('Agent batch worker lock unavailable')
        if create:
            raise ValueError('暂时无法登记批次执行，请查看后端日志。')
        return None


def _work_batch(owner, work, *, for_update=False):
    batch_id = work['batch_id']
    if work['kind'] == 'batch_format' and batch_id is None and work['state'] in {'starting', 'failed'} and work['files']:
        # The business transaction may have committed before the local work link.
        from models import BatchJob
        source = str(Path(work['files'][0]['path']).parent)
        matches = BatchJob.query.filter_by(operator_id=int(owner), directory_path=source).limit(2).all()
        if len(matches) == 1:
            batch_id = matches[0].id
    if batch_id:
        from services.agent_batch_service import owned_batch
        return owned_batch(owner, batch_id, for_update=for_update)
    return None


def _pending_batch_papers(batch):
    from models import PaperCheckResult
    from services.agent_batch_service import _safe_artifact

    papers = PaperCheckResult.query.filter_by(batch_job_id=batch.id).populate_existing().all()
    pending = [paper for paper in papers if paper.check_status == 'pending']
    if not papers or len(papers) != batch.total_papers or any(
        paper.check_status not in {'pending', 'completed', 'failed'} for paper in papers
    ):
        return len(pending), '批次记录不完整，不能安全续做。'
    if any(not _safe_artifact(paper.original_path, batch) for paper in pending):
        return len(pending), '有未完成论文的原件不可读取，不能安全续做。'
    return len(pending), None


def get_work(owner, token):
    store = WorkStore()
    work = store.get(token, owner)
    public = store.public(token, owner)
    if work['kind'] == 'pdf_extract':
        from services.agent_pdf_work_service import pdf_status
        return pdf_status(store, work, public)
    lease = _worker_lease(store, token)
    try:
        batch = _work_batch(owner, work)
        if batch:
            public.update(batch_id=batch.id, status=batch.status, processed=batch.processed, total=batch.total_papers,
                          completed=batch.passed, failed=batch.failed)
            if lease and batch.status in {'running', 'cancelling'}:
                public.update(status='interrupted', can_resume=False, stop_pending=batch.status == 'cancelling')
                if batch.status == 'running':
                    count, reason = _pending_batch_papers(batch)
                    public.update(remaining=count, can_resume=reason is None, resume_block_reason=reason)
    finally:
        if lease:
            lease.release()
    return public


def cancel_work(owner, token):
    from models import BatchJob, db
    store = WorkStore()
    work = store.get(token, owner)
    if work['kind'] != 'batch_format':
        raise ValueError('当前PDF提取不支持撤销已发送的远端任务；可稍后查询结果。')
    with _LAUNCH_LOCK:
        lease = _worker_lease(store, token)
        try:
            batch = _work_batch(owner, work)
            if not batch:
                raise ValueError('当前没有可停止的批次。')
            statuses = {'running', 'cancelling'} if lease else {'running'}
            values = {'status': 'cancelled', 'completed_at': datetime.now()} if lease else {'status': 'cancelling'}
            changed = BatchJob.query.filter(BatchJob.id == batch.id, BatchJob.operator_id == int(owner),
                                            BatchJob.status.in_(statuses)).update(values, synchronize_session=False)
            if not changed:
                db.session.rollback()
                raise ValueError('批次已结束或已请求停止，请查询最新状态。')
            db.session.commit()
        finally:
            if lease:
                lease.release()
    return get_work(owner, token)


def resume_batch(owner, token):
    from models import db
    from services.batch_check_service import BatchCheckService
    store = WorkStore()
    work = store.get(token, owner)
    if work['kind'] != 'batch_format':
        raise ValueError('只有批量格式检测支持续做。')
    with _LAUNCH_LOCK:
        lease = _worker_lease(store, token)
        if not lease:
            raise ValueError('批次仍在执行，或没有可核验的中断记录。请先查询进度。')
        with lease:
            try:
                batch = _work_batch(owner, work, for_update=True)
                if not batch or batch.status != 'running':
                    raise ValueError('仅执行中断且未请求停止的批次可以续做。')
                _, reason = _pending_batch_papers(batch)
                if reason:
                    raise ValueError(reason)
                batch_id = batch.id
                db.session.commit()
                lease.start(BatchCheckService()._run_batch_check, batch_id)
            except Exception:
                db.session.rollback()
                raise
    return get_work(owner, token)


def retry_failed(owner, token):
    from models import PaperCheckResult, db
    from services.batch_check_service import BatchCheckService
    store = WorkStore()
    work = store.get(token, owner)
    with _LAUNCH_LOCK:
        if work['kind'] != 'batch_format':
            raise ValueError('PDF远端任务不自动重试，避免重复上传与费用。')
        batch = _work_batch(owner, work)
        if not batch or batch.status != 'completed':
            raise ValueError('仅已完成批次可以重试失败论文。')
        lease = _worker_lease(store, token, create=True)
        if not lease:
            raise ValueError('批次仍在执行，请稍后查询。')
        with lease:
            try:
                batch = _work_batch(owner, work, for_update=True)
                if not batch or batch.status != 'completed':
                    raise ValueError('仅已完成批次可以重试失败论文。')
                failed = PaperCheckResult.query.filter_by(batch_job_id=batch.id, check_status='failed').all()
                if not failed:
                    raise ValueError('该批次没有执行失败的论文；格式未达标不是执行失败。')
                batch_id = batch.id
                for paper in failed:
                    paper.check_status, paper.error_message = 'pending', None
                    paper.completed_at = None
                completed = PaperCheckResult.query.filter_by(batch_job_id=batch_id, check_status='completed').count()
                batch.processed, batch.passed, batch.failed = completed, completed, 0
                batch.status, batch.completed_at = 'running', None
                db.session.commit()
                lease.start(BatchCheckService()._run_batch_check, batch_id)
            except Exception:
                db.session.rollback()
                raise
    return get_work(owner, token)
