"""Explicit local parsing, human annotation and opt-in cloud indexing of reference papers."""

from flask import Blueprint, jsonify, request
from flask_security import auth_required, current_user
from werkzeug.exceptions import RequestEntityTooLarge
from blueprints.knowledge import can_manage, expected_version
from services.paper_reference_index import PaperReferenceIndex, ReferenceConflict
from services.paper_embedding_service import preview_index, build_index
from services.paper_writing_guide import paper_writing_guide
from services.paper_writing_outline import writing_outline
from services.paper_outline_refinement import preview_outline_refinement, refine_outline
from services.paper_outline_draft import PaperOutlineDraft
from services.writing_advice import AdviceProblem
from services.writing_requirements import DraftConflict

paper_references_bp = Blueprint('paper_references', __name__, url_prefix='/api/paper-references')


@paper_references_bp.after_request
def private_response(response):
    response.headers['Cache-Control'] = 'private, no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response


@paper_references_bp.route('/outline-draft', methods=['GET', 'PUT', 'DELETE'])
@auth_required()
def outline_draft():
    try:
        request.max_content_length = 16 * 1024
        owner, owner_id = str(current_user.fs_uniquifier), current_user.id
        store = PaperOutlineDraft()
        if request.method == 'GET':
            if list(request.args.items(multi=True)) not in ([], [('summary', '1')]):
                raise ValueError('提纲草稿查询参数不正确。')
            data = store.get(owner, owner_id, request.args.get('summary') == '1')
        elif request.method == 'PUT':
            data = store.put(owner, owner_id, request.get_json(silent=True))
        else:
            data = store.remove(owner, request.get_json(silent=True))
        return jsonify(success=True, data=data)
    except DraftConflict:
        return jsonify(success=False, code='outline_draft_conflict', message='提纲草稿已在其他页面更新。请重新打开草稿查看；当前提纲仍可下载。'), 409
    except (ReferenceConflict, FileNotFoundError):
        return jsonify(success=False, message='参考论文版本已变化或不可用，未覆盖已保存草稿。'), 409
    except RequestEntityTooLarge:
        return jsonify(success=False, message='提纲草稿请求过大。'), 413
    except ValueError as exc:
        return jsonify(success=False, message=str(exc)), 422
    except Exception:
        return jsonify(success=False, message='提纲草稿暂不可用，请稍后重试。'), 503


@paper_references_bp.get('/outcome-queue')
@auth_required()
def outcome_queue():
    if not can_manage():
        return jsonify(success=False, message='仅教务秘书或管理员可查看成果形式审核清单。'), 403
    try:
        return jsonify(success=True, data=PaperReferenceIndex().outcome_queue())
    except Exception:
        return jsonify(success=False, message='成果形式审核清单暂未加载，请刷新后重试。'), 503


@paper_references_bp.route('/<resource_id>/writing-guide', methods=['GET', 'POST'])
@auth_required()
def writing_guide(resource_id):
    try:
        if request.method == 'POST':
            request.max_content_length = 8 * 1024
            body = request.get_json(silent=True)
            if (request.args or not isinstance(body, dict) or set(body) != {'expected_sha256', 'outcome_type', 'subject', 'focus'}
                    or not isinstance(body['subject'], str)):
                raise ValueError('章节推荐请求格式不正确。')
            data = paper_writing_guide(current_user.id, resource_id, body['expected_sha256'], body['outcome_type'],
                                      subject=body['subject'], focus=body['focus'])
        else:
            if set(request.args) - {'expected_sha256', 'outcome_type'} or any(len(values) != 1 for _, values in request.args.lists()):
                raise ValueError('论文写法参考请求参数不正确。')
            data = paper_writing_guide(current_user.id, resource_id, request.args.get('expected_sha256'),
                                      request.args.get('outcome_type', 'unspecified'))
        return jsonify(success=True, data=data)
    except RequestEntityTooLarge:
        return jsonify(success=False, message='章节推荐请求过大。'), 413
    except ReferenceConflict as exc:
        return jsonify(success=False, message=str(exc)), 409
    except ValueError as exc:
        return jsonify(success=False, message=str(exc)), 422
    except Exception:
        return jsonify(success=False, message='论文写法参考暂不可用，请刷新后重试。'), 503


@paper_references_bp.post('/<resource_id>/writing-outline')
@auth_required()
def create_writing_outline(resource_id):
    try:
        request.max_content_length = 8 * 1024
        return jsonify(success=True, data=writing_outline(current_user.id, resource_id, request.get_json(silent=True)))
    except RequestEntityTooLarge:
        return jsonify(success=False, message='提纲请求过大。'), 413
    except ReferenceConflict as exc:
        return jsonify(success=False, message=str(exc)), 409
    except ValueError as exc:
        return jsonify(success=False, message=str(exc)), 422
    except Exception:
        return jsonify(success=False, message='本地提纲未整理完成，请重试。'), 503


@paper_references_bp.post('/<resource_id>/writing-outline/refinement/preview')
@paper_references_bp.post('/<resource_id>/writing-outline/refinement/generate')
@auth_required()
def writing_outline_refinement(resource_id):
    try:
        request.max_content_length = 8 * 1024
        owner, scope = current_user.id, str(current_user.fs_uniquifier)
        body = request.get_json(silent=True)
        action = preview_outline_refinement if request.path.endswith('/preview') else refine_outline
        return jsonify(success=True, data=action(owner, scope, resource_id, body))
    except RequestEntityTooLarge:
        return jsonify(success=False, message='提纲细化请求过大。'), 413
    except AdviceProblem as exc:
        return jsonify(success=False, code=exc.code, message=exc.message), exc.status
    except ReferenceConflict as exc:
        return jsonify(success=False, message=str(exc)), 409
    except ValueError as exc:
        return jsonify(success=False, message=str(exc)), 422
    except Exception:
        return jsonify(success=False, message='本地细化暂不可用；原提纲仍保留。'), 503


@paper_references_bp.route('/<resource_id>', methods=['GET', 'POST', 'PUT'])
@paper_references_bp.put('/<resource_id>/outcome-review')
@paper_references_bp.post('/<resource_id>/embedding/preview')
@paper_references_bp.post('/<resource_id>/embedding')
@auth_required()
def reference_paper(resource_id):
    try:
        request.max_content_length = 16 * 1024
        owner, scope = current_user.id, str(current_user.fs_uniquifier)
        store = PaperReferenceIndex()
        if request.method == 'GET':
            return jsonify(success=True, data=store.get(owner, resource_id, include_review_suggestion=can_manage(), expected=expected_version()))
        if not can_manage():
            return jsonify(success=False, message='仅教务秘书或管理员可维护参考论文。'), 403
        body = request.get_json(silent=True)
        if request.path.endswith('/embedding/preview'):
            if body != {}:
                raise ValueError('预览请求格式不正确。')
            data = preview_index(owner, scope, resource_id)
        elif request.path.endswith('/embedding'):
            data = build_index(owner, scope, resource_id, body)
        elif request.path.endswith('/outcome-review'):
            data = store.review_outcome(owner, scope, resource_id, body)
        elif request.method == 'PUT':
            data = store.update(owner, resource_id, body)
        else:
            if not isinstance(body, dict) or set(body) != {'sha256'}:
                raise ValueError('请确认资料版本后解析。')
            data = store.parse(owner, resource_id, body['sha256'])
        return jsonify(success=True, data=data)
    except RequestEntityTooLarge:
        return jsonify(success=False, message='请求过大。'), 413
    except PermissionError as exc:
        return jsonify(success=False, message=str(exc)), 403
    except ReferenceConflict as exc:
        return jsonify(success=False, message=str(exc)), 409
    except ValueError as exc:
        return jsonify(success=False, message=str(exc)), 422
    except RuntimeError as exc:
        return jsonify(success=False, message=str(exc)), 503
    except Exception:
        return jsonify(success=False, message='参考论文处理未完成，请核对文件和索引状态后重试。'), 422
