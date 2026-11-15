"""Only the signed-in account may read or change its private writing draft."""

from io import BytesIO

from flask import Blueprint, current_app, jsonify, request, send_file
from flask_security import auth_required, current_user
from werkzeug.exceptions import RequestEntityTooLarge

from services.writing_requirements import DraftConflict, WritingRequirements, validate_fields
from services.writing_resource_matches import match_writing_resources, validate_match_request
from services.writing_advice import AdviceProblem, generate_advice, preview_advice
from services.writing_advice_history import AdviceHistoryProblem, WritingAdviceHistory


writing_requirements_bp = Blueprint('writing_requirements', __name__, url_prefix='/api/writing-requirements')


@writing_requirements_bp.after_request
def private_response(response):
    response.headers['Cache-Control'] = 'private, no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response


@writing_requirements_bp.post('/matches')
@auth_required()
def writing_resource_matches():
    try:
        request.max_content_length = 32 * 1024
        fields, pages, size = validate_match_request(request.get_json(silent=True))
        return jsonify(success=True, data=match_writing_resources(current_user.id, fields, pages, size))
    except RequestEntityTooLarge:
        return jsonify(success=False, message='写作需求请求过大。'), 413
    except ValueError as exc:
        return jsonify(success=False, message=str(exc)), 400
    except Exception:
        current_app.logger.exception('Local writing resource matching failed')
        return jsonify(success=False, message='本地资料暂未匹配成功，请稍后重试。'), 500


@writing_requirements_bp.post('/advice/preview')
@writing_requirements_bp.post('/advice/generate')
@auth_required()
def writing_advice():
    try:
        request.max_content_length = 32 * 1024
        body = request.get_json(silent=True)
        generation = request.path.endswith('/generate')
        allowed = {'fields', 'preview_token', 'consent'} if generation else {'fields'}
        if not isinstance(body, dict) or set(body) != allowed:
            raise ValueError('写作建议请求格式不正确。')
        fields, _, _ = validate_match_request({'fields': body['fields']})
        data = generate_advice(current_user.id, fields, body['preview_token'], body['consent'], history_owner=str(current_user.fs_uniquifier)) if generation else preview_advice(current_user.id, fields)
        return jsonify(success=True, data=data)
    except AdviceProblem as exc:
        return jsonify(success=False, code=exc.code, message=exc.message), exc.status
    except RequestEntityTooLarge:
        return jsonify(success=False, message='写作需求请求过大。'), 413
    except ValueError as exc:
        return jsonify(success=False, message=str(exc)), 400
    except Exception:
        current_app.logger.error('Writing guidance request failed')
        return jsonify(success=False, message='写作建议暂不可用，请稍后重试。'), 500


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
