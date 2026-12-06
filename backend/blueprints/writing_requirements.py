"""Only the signed-in account may read or change its private writing draft."""

from io import BytesIO
from traceback import extract_tb

from flask import Blueprint, current_app, jsonify, request, send_file
from flask_security import auth_required, current_user
from werkzeug.exceptions import RequestEntityTooLarge

from services.writing_requirements import DraftConflict, WritingRequirements, validate_fields
from services.writing_resource_matches import match_writing_resources, validate_match_request
from services.writing_advice import AdviceProblem, generate_advice, preview_advice
from services.writing_advice_history import AdviceHistoryProblem, WritingAdviceHistory
from services.writing_evidence_history import EvidenceHistoryProblem, WritingEvidenceHistory, evidence_save_receipt
from services.writing_evidence_review import EvidencePreviewChanged, preview_evidence_conditions, suggest_evidence_terms, verify_evidence_conditions
from services.local_paper_embeddings import start_reference_model_prewarm


writing_requirements_bp = Blueprint('writing_requirements', __name__, url_prefix='/api/writing-requirements')


@writing_requirements_bp.after_request
def private_response(response):
    response.headers['Cache-Control'] = 'private, no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response


@writing_requirements_bp.post('/evidence/preview')
@writing_requirements_bp.post('/evidence/history/<identifier>/reuse')
@writing_requirements_bp.post('/evidence/check')
@writing_requirements_bp.post('/evidence/terms')
@auth_required()
def writing_evidence_review(identifier=None):
    try:
        request.max_content_length = 32 * 1024
        body = request.get_json(silent=True)
        scope = str(current_user.fs_uniquifier)
        if identifier is not None or request.path.endswith('/preview'):
            saved = None
            if identifier is not None:
                saved = WritingEvidenceHistory().get(scope, identifier)
                if saved is None:
                    return jsonify(success=False, message='核对历史不存在或不属于当前账号。'), 404
            data = preview_evidence_conditions(scope, body, saved=saved)
            if any(row['mode'] != 'excluded' for row in data['conditions']):
                start_reference_model_prewarm()
        elif request.path.endswith('/terms'):
            data = suggest_evidence_terms(current_user.id, scope, body)
        else:
            data = verify_evidence_conditions(current_user.id, scope, body)
            data.update(evidence_save_receipt(scope, body['fields'], body['conditions'], data))
        return jsonify(success=True, data=data)
    except EvidencePreviewChanged as exc:
        return jsonify(success=False, message=str(exc)), 409
    except RequestEntityTooLarge:
        return jsonify(success=False, message='核对请求过大。'), 413
    except ValueError as exc:
        return jsonify(success=False, message=str(exc)), 400
    except Exception:
        current_app.logger.error('Local writing evidence review failed')
        return jsonify(success=False, message='本地原文核对未完成，请重试。'), 500


@writing_requirements_bp.route('/evidence/history', methods=['GET', 'POST'])
@writing_requirements_bp.route('/evidence/history/<identifier>', methods=['GET', 'DELETE'])
@auth_required()
def writing_evidence_history(identifier=None):
    try:
        request.max_content_length = 160 * 1024
        owner = str(current_user.fs_uniquifier)
        if request.method == 'POST':
            body = request.get_json(silent=True)
            if not isinstance(body, dict) or set(body) != {'save_token'}:
                raise ValueError('请提交本次核对结果的保存凭证。')
            record, created = WritingEvidenceHistory().save(owner, body['save_token'])
            return jsonify(success=True, data=record, created=created)
        store = WritingEvidenceHistory()
        if identifier is None:
            return jsonify(success=True, data=store.catalog(owner, request.args))
        if request.method == 'DELETE':
            record = {'id': identifier, 'deleted': True} if store.remove(owner, identifier) else None
        else:
            record = store.get(owner, identifier)
        if record is None:
            return jsonify(success=False, message='核对历史不存在或不属于当前账号。'), 404
        return jsonify(success=True, data=record)
    except EvidenceHistoryProblem as exc:
        return jsonify(success=False, code=exc.code, message=exc.message), exc.status
    except RequestEntityTooLarge:
        return jsonify(success=False, message='保存请求过大，本次记录仍可下载。'), 413
    except (ValueError, OverflowError) as exc:
        return jsonify(success=False, message=str(exc)), 400
    except Exception:
        current_app.logger.error('Writing evidence history request failed')
        return jsonify(success=False, message='核对历史操作未确认完成，请刷新后查看。'), 500


@writing_requirements_bp.post('/matches')
@auth_required()
def writing_resource_matches():
    try:
        request.max_content_length = 32 * 1024
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            raise ValueError('资料匹配请求格式不正确。')
        body = dict(body)
        semantic = body.pop('semantic_consent', False)
        if type(semantic) is not bool:
            raise ValueError('智能匹配确认参数不正确。')
        fields, pages, size = validate_match_request(body)
        vector = None
        if semantic:
            if not any(fields[key].strip() for key in ('title', 'discipline', 'direction', 'requirements')):
                raise ValueError('请先填写写作需求，再进行语义匹配。')
            from services.paper_embedding_service import embed_query
            _, vector = embed_query(current_user.id, str(current_user.fs_uniquifier), fields)
        return jsonify(success=True, data=match_writing_resources(current_user.id, fields, pages, size, vector))
    except RuntimeError:
        return jsonify(success=False, code='embedding_unavailable', message='智能匹配暂不可用，请稍后重试，或关闭智能匹配后使用本地检索。'), 503
    except RequestEntityTooLarge:
        return jsonify(success=False, message='写作需求请求过大。'), 413
    except ValueError as exc:
        return jsonify(success=False, message=str(exc)), 400
    except Exception:
        current_app.logger.error('Writing resource matching failed')
        return jsonify(success=False, message='资料暂未匹配成功，请稍后重试。'), 500


@writing_requirements_bp.post('/advice/preview')
@writing_requirements_bp.post('/advice/generate')
@auth_required()
def writing_advice():
    generation = request.path.endswith('/generate')
    try:
        request.max_content_length = 64 * 1024
        body = request.get_json(silent=True)
        required = {'fields', 'preview_token', 'consent'} if generation else {'fields'}
        allowed = required | {'evidence_token'}
        if not generation:
            allowed |= {'semantic_consent', 'retrieval_mode'}
        if not isinstance(body, dict) or not required.issubset(body) or set(body) - allowed:
            raise ValueError('写作建议请求格式不正确。')
        if 'semantic_consent' in body and type(body['semantic_consent']) is not bool:
            raise ValueError('语义匹配确认参数不正确。')
        if 'retrieval_mode' in body and body['retrieval_mode'] not in ('auto', 'local', 'research'):
            raise ValueError('参考资料检索方式不正确。')
        if body.get('retrieval_mode') == 'local' and body.get('semantic_consent'):
            raise ValueError('本地检索不需要发送语义匹配确认。')
        if 'evidence_token' in body and (not isinstance(body['evidence_token'], str) or not 1 <= len(body['evidence_token']) <= 16000):
            raise ValueError('本地核对凭证不正确。')
        fields, _, _ = validate_match_request({'fields': body['fields']})
        if generation:
            data = generate_advice(current_user.id, fields, body['preview_token'], body['consent'],
                                   history_owner=str(current_user.fs_uniquifier), evidence_token=body.get('evidence_token'))
        else:
            data = preview_advice(current_user.id, fields, body.get('semantic_consent', False),
                                  str(current_user.fs_uniquifier), body.get('retrieval_mode'), evidence_token=body.get('evidence_token'))
        return jsonify(success=True, data=data)
    except AdviceProblem as exc:
        return jsonify(success=False, code=exc.code, message=exc.message), exc.status
    except RuntimeError:
        return jsonify(success=False, code='embedding_unavailable', message='智能匹配未完成，本次没有自动重试或改用本地结果。请稍后重新预览，或选择仅本地检索。'), 503
    except RequestEntityTooLarge:
        return jsonify(success=False, message='写作需求请求过大。'), 413
    except ValueError as exc:
        return jsonify(success=False, message=str(exc)), 400
    except Exception as exc:
        phase = 'generate' if generation else 'preview'
        origin = extract_tb(exc.__traceback__)[-1]
        # Log the failing call site, not the student's fields, excerpts or exception payload.
        current_app.logger.error('Writing guidance %s failed: %s at %s:%d (%s)',
                                 phase, type(exc).__name__, origin.filename, origin.lineno, origin.name)
        message = ('写作建议生成未确认完成，请先查看建议历史，再决定是否重试。' if generation else
                   '准备写作参考资料时出错，尚未开始生成建议。无需重新填写需求。')
        return jsonify(success=False, code='advice_' + phase + '_failed', message=message), 500


@writing_requirements_bp.route('/advice/history', methods=['GET', 'POST'])
@writing_requirements_bp.route('/advice/history/<identifier>', methods=['GET', 'DELETE'])
@auth_required()
def writing_advice_history(identifier=None):
    try:
        request.max_content_length = 300 * 1024
        owner = str(current_user.fs_uniquifier)
        if request.method == 'POST':
            body = request.get_json(silent=True)
            if not isinstance(body, dict) or set(body) != {'save_token'}:
                raise ValueError('请提交生成结果的保存凭证，不接受自行修改的建议正文。')
            data, created = WritingAdviceHistory().save(owner, body['save_token'])
            return jsonify(success=True, data=data, created=created)
        store = WritingAdviceHistory()
        if identifier is None:
            return jsonify(success=True, data=store.catalog(owner, request.args))
        if request.method == 'DELETE':
            if not store.remove(owner, identifier):
                return jsonify(success=False, message='建议历史不存在或不属于当前账号。'), 404
            return jsonify(success=True, data={'id': identifier, 'deleted': True})
        data = store.get(owner, identifier)
        if data is None:
            return jsonify(success=False, message='建议历史不存在或不属于当前账号。'), 404
        return jsonify(success=True, data=data)
    except AdviceHistoryProblem as exc:
        return jsonify(success=False, code=exc.code, message=exc.message), exc.status
    except RequestEntityTooLarge:
        return jsonify(success=False, message='保存请求过大，当前建议仍可下载。'), 413
    except (ValueError, OverflowError):
        return jsonify(success=False, message='建议历史请求或筛选参数不正确。'), 400
    except Exception:
        current_app.logger.error('Writing guidance history request failed')
        return jsonify(success=False, message='建议历史操作未确认完成，请刷新历史核对；不会自动重试。'), 500


@writing_requirements_bp.route('/draft', methods=['GET', 'PUT', 'DELETE'])
@writing_requirements_bp.route('/draft/attachment', methods=['POST', 'DELETE'])
@writing_requirements_bp.route('/draft/attachment/text', methods=['GET'])
@writing_requirements_bp.route('/draft/attachment/download', methods=['GET'])
@auth_required()
def writing_draft():
    owner = str(current_user.fs_uniquifier)
    try:
        if request.method == 'POST':
            request.max_content_length = 21 * 1024 * 1024
        store = WritingRequirements()
        if request.path.endswith('/download'):
            raw, filename = store.download(owner)
            response = send_file(BytesIO(raw), as_attachment=True, download_name=filename, max_age=0)
        elif request.path.endswith('/text'):
            attachment = store.attachment(owner)
            response = jsonify(success=True, data={'id': attachment['id'], 'text': attachment['text']})
        elif request.method == 'GET':
            response = jsonify(success=True, data=store.public(store.get(owner)))
        else:
            if request.method == 'POST' and request.content_length and request.content_length > 21 * 1024 * 1024:
                raise RequestEntityTooLarge()
            body = request.form if request.method == 'POST' else request.get_json(silent=True)
            if not isinstance(body, dict) and request.method != 'POST':
                raise ValueError('请求内容无效。')
            expected = body.get('revision')
            if request.method == 'POST':
                file = request.files.get('file')
                if not file:
                    raise ValueError('请选择需求附件。')
                data = store.upload(owner, expected, file)
            elif request.method == 'PUT':
                data = store.update(owner, expected, fields=validate_fields(body.get('fields')))
            else:
                is_attachment = request.path.endswith('/attachment')
                data = store.update(owner, expected, replace_attachment=is_attachment, clear=not is_attachment)
            response = jsonify(success=True, data=data)
        return response
    except DraftConflict:
        return jsonify(success=False, code='draft_conflict', message='此需求已在其他页面更新。当前输入已保留，请重新加载已保存版本后再操作。'), 409
    except FileNotFoundError:
        return jsonify(success=False, message='当前账号没有可用的需求附件。'), 404
    except RequestEntityTooLarge:
        return jsonify(success=False, message='附件不得超过 20 MB。'), 413
    except ValueError as exc:
        return jsonify(success=False, message=str(exc)), 400
    except Exception:
        current_app.logger.exception('Writing draft request failed')
        return jsonify(success=False, message='需求暂未保存或解析，请稍后重试。原已保存内容仍保留。'), 500
