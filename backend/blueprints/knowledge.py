"""Authenticated browsing of a local catalog, independent of the detector."""

from io import BytesIO
import re
from flask import Blueprint, jsonify, request, send_file, current_app
from flask_security import auth_required, current_user
from agent.role_policy import normalize_role
from services.knowledge_catalog import KnowledgeCatalog, BUILTINS, builtin_resource
from services.knowledge_papers import file_hash, is_archived_reference
from agent.knowledge_search import PaperKnowledge

knowledge_bp = Blueprint('knowledge', __name__, url_prefix='/api/knowledge')


class SourceVersionChanged(ValueError):
    pass


def expected_version():
    value = request.args.get('expected_sha256')
    if value is not None and not re.fullmatch(r'[a-f0-9]{64}', value):
        raise ValueError('资料版本校验参数不正确。')
    return value


def check_version(row, expected):
    if expected is not None and row.get('sha256') != expected:
        raise SourceVersionChanged('资料版本已变化，请重新匹配或刷新目录；未使用其他版本代替。')


@knowledge_bp.after_request
def private_response(response):
    response.headers['Cache-Control'] = 'private, no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response


@knowledge_bp.get('/search')
@auth_required()
def search_knowledge():
    try:
        result = PaperKnowledge(current_app.config.get('AGENT_KNOWLEDGE_DIR')).search(
            request.args.get('q', ''), int(request.args.get('limit', '6')))
        return jsonify(result), 200 if result['success'] else 400
    except ValueError:
        return jsonify({'success': False, 'message': '查询数量不正确。'}), 400


@knowledge_bp.get('/citations/<citation_id>')
@auth_required()
def knowledge_citation(citation_id):
    try:
        expected = expected_version()
    except ValueError as exc:
        return jsonify(success=False, message=str(exc)), 400
    try:
        try:
            row = PaperKnowledge(current_app.config.get('AGENT_KNOWLEDGE_DIR')).excerpt(citation_id)
        except ValueError:
            from services.paper_reference_index import PaperReferenceIndex
            row = PaperReferenceIndex().excerpt(current_user.id, citation_id)
        check_version(row, expected)
        return jsonify({'success': True, 'data': row})
    except SourceVersionChanged as exc:
        return jsonify(success=False, message=str(exc)), 409
    except ValueError as exc:
        return jsonify({'success': False, 'message': str(exc)}), 404


def can_manage():
    return normalize_role([role.name for role in current_user.roles]) in {'secretary', 'admin'}


@knowledge_bp.get('/resources')
@auth_required()
def resources():
    try:
        data = KnowledgeCatalog().catalog(current_user.id, category=request.args.get('category', ''),
            kind=request.args.get('kind', ''), query=request.args.get('q', '').strip(),
            offset=int(request.args.get('offset', '0')), limit=int(request.args.get('limit', '20')),
            year=request.args.get('year', ''), file_type=request.args.get('file_type', ''))
        data['can_manage'] = can_manage()
        return jsonify({'success': True, 'data': data})
    except ValueError as exc:
        return jsonify({'success': False, 'message': str(exc)}), 400


@knowledge_bp.post('/resources')
@auth_required()
def upload_resource():
    if not can_manage():
        return jsonify({'success': False, 'message': '仅教务秘书或管理员可添加资料。'}), 403
    if request.content_length and request.content_length > 21 * 1024 * 1024:
        return jsonify({'success': False, 'message': '上传请求过大，单份资料限20MB。'}), 413
    try:
        row = KnowledgeCatalog().upload(current_user.id, request.form, request.files.get('file'))
        return jsonify({'success': True, 'data': row}), 201
    except ValueError as exc:
        return jsonify({'success': False, 'message': str(exc)}), 400


@knowledge_bp.get('/resources/<resource_id>')
@auth_required()
def preview_resource(resource_id):
    try:
        expected = expected_version()
        offset, limit = int(request.args.get('offset', '0')), int(request.args.get('limit', '25'))
        if offset < 0 or not 1 <= limit <= 100 or len(request.args.get('q', '')) > 100:
            raise ValueError('资源查询参数不正确。')
    except ValueError:
        return jsonify({'success': False, 'message': '资源查询参数不正确。'}), 400
    try:
        store = KnowledgeCatalog()
        data = store.preview(current_user.id, resource_id, request.args.get('q', ''), offset, limit)
        check_version(data['resource'], expected)
        if expected is not None and not data['resource'].get('builtin'):
            # Uploaded previews read mutable files; verify the saved file before returning its content.
            try:
                uploaded = store.get(current_user.id, resource_id)
            except ValueError:
                uploaded = None
            if uploaded is not None and file_hash(store.safe_path(uploaded)) != expected:
                raise SourceVersionChanged('资料原件与收录版本不一致，请重新核对资料。')
        return jsonify({'success': True, 'data': data})
    except SourceVersionChanged as exc:
        return jsonify(success=False, message=str(exc)), 409
    except ValueError as exc:
        return jsonify({'success': False, 'message': str(exc)}), 404
    except Exception:
        current_app.logger.exception('Knowledge resource preview failed: resource=%s', resource_id)
        return jsonify({'success': False, 'message': '暂时无法预览此文件，可下载原件查看。'}), 422


@knowledge_bp.get('/resources/<resource_id>/download')
@auth_required()
def download_resource(resource_id):
    try:
        expected = expected_version()
        file_type = request.args.get('file_type')
        display = request.args.get('display', 'attachment')
        if display not in ('attachment', 'inline'):
            raise ValueError('不支持该原件打开方式。')
        if file_type not in (None, 'PDF'):
            raise ValueError('不支持该附件格式。')
    except ValueError as exc:
        return jsonify(success=False, message=str(exc)), 400
    try:
        if file_type == 'PDF':
            from services.paper_reference_index import PaperReferenceIndex
            row, path = PaperReferenceIndex().pdf_asset(resource_id)
            if row.get('downloadable') is False:
                raise PermissionError('该论文仅供系统内检索和查看摘录，不能下载原件。')
            check_version(row, expected)
            response = send_file(path, as_attachment=display != 'inline', download_name=row['filename'], mimetype='application/pdf')
        elif resource_id in BUILTINS:
            if display == 'inline':
                return jsonify(success=False, message='只有 PDF 原件支持全文预览。'), 415
            row = builtin_resource(resource_id)
            check_version(row, expected)
            response = send_file(BytesIO(row['_content']), as_attachment=True, download_name=row['filename'], mimetype='application/json')
        else:
            store = KnowledgeCatalog()
            if resource_id in {row['id'] for row in store.knowledge.documents()}:
                row, path = store.knowledge.asset(resource_id)
            elif resource_id in {row['id'] for row in store.terms.resources()}:
                row, path = store.terms.asset(resource_id)
            elif is_archived_reference(resource_id):
                from services.paper_reference_index import PaperReferenceIndex
                index = PaperReferenceIndex()
                if index.curated_paper(resource_id)['file_type'] == 'PDF':
                    row, path = index.pdf_asset(resource_id)
                else:
                    row, path = store.papers.asset(resource_id)
            else:
                row = store.get(current_user.id, resource_id)
                path = store.safe_path(row)
            if row.get('downloadable') is False:
                raise PermissionError('该论文仅开放章节与摘录，不提供全文原件。')
            check_version(row, expected)
            if expected is not None and file_hash(path) != expected:
                raise SourceVersionChanged('资料原件与收录版本不一致，请重新核对资料。')
            if display == 'inline' and path.suffix.lower() != '.pdf':
                return jsonify(success=False, message='只有 PDF 原件支持全文预览。'), 415
            response = send_file(path, as_attachment=display != 'inline', download_name=row['filename'],
                                 mimetype='application/pdf' if display == 'inline' else None)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Cache-Control'] = 'private, no-store'
        return response
    except SourceVersionChanged as exc:
        return jsonify(success=False, message=str(exc)), 409
    except PermissionError as exc:
        return jsonify(success=False, message=str(exc)), 403
    except ValueError as exc:
        return jsonify({'success': False, 'message': str(exc)}), 404


@knowledge_bp.delete('/resources/<resource_id>')
@auth_required()
def remove_resource(resource_id):
    if not can_manage():
        return jsonify({'success': False, 'message': '当前角色不能移除资料。'}), 403
    try:
        KnowledgeCatalog().remove(current_user.id, resource_id)
        return jsonify({'success': True})
    except ValueError as exc:
        return jsonify({'success': False, 'message': str(exc)}), 404
