"""Adapt the existing English journal checker to the current report contract."""

from datetime import datetime
import hashlib
import json
import logging
import re
from pathlib import Path
from uuid import uuid4

from services.paper_format_detector import PaperFormatDetector
from services.paper_format_service import ChinesePaperFormatService, serialized_check
from services.document_annotator import create_document_copy, parse_issues_from_reports, add_all_comments
from services.annotation_package import preserve_original_parts
from agent.format_profiles import ENGLISH_DEFAULT_MODULES, ENGLISH_MODULES

logger = logging.getLogger(__name__)
DEFAULT_MODULES = ENGLISH_DEFAULT_MODULES
SUPPORTED_MODULES = ENGLISH_MODULES


class EnglishPaperFormatService(ChinesePaperFormatService):
    def __init__(self):
        self.detector = PaperFormatDetector()

    def _normalize_report(self, report, module_name):
        adapted = dict(report)
        if module_name == 'Table' and not report.get('error'):
            adapted['tables'] = [{**table, 'caption_en_format': table.get('caption_format', {}),
                'table_content_alignment': table.get('table_alignment', {})}
                for table in report.get('tables', [])]
        if isinstance(adapted.get('summary'), dict):
            adapted['summary'] = [f'{key}: {value}' for key, value in adapted['summary'].items()]
        result = super()._normalize_report(adapted, module_name)
        if module_name == 'Figure' and isinstance(report.get('overall'), dict):
            result['checks']['整体检查'] = self._make_json_serializable(report['overall'])
        return result

    @serialized_check
    def check_all(self, docx_path, enable_figure_api=False, enable_classification_api=False,
                  modules=None, reports_dir=None, annotate_dir=None, skip_checks=None):
        chosen = list(DEFAULT_MODULES) if modules is None else modules
        if (not isinstance(chosen, list) or not chosen
                or any(not isinstance(name, str) or name not in SUPPORTED_MODULES for name in chosen)
                or len(set(chosen)) != len(chosen)):
            return self._format_response(False, message='英文检测模块不正确；当前未接入英文参考文献和目录检测。', status_code=400)
        if enable_figure_api or enable_classification_api:
            return self._format_response(False, message='英文期刊检测当前仅启用本地规则，不调用图像内容或分类号外部API。', status_code=400)
        source = Path(docx_path)
        if not source.is_file() or source.suffix.lower() != '.docx':
            return self._format_response(False, message='英文格式检测需要原始DOCX，PDF不支持此项检测。', status_code=400)
        if not reports_dir or not annotate_dir:
            return self._format_response(False, message='未配置检测报告及批注目录。', status_code=500)
        try:
            files = {}
            for module in chosen:
                path = self.detector.templates_dir / (module + '.json')
                files['services/paper_detect_templates/' + path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
            snapshot = {'kind': 'project_format_templates', 'schema_version': 1, 'files': files,
                'sha256': hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()}
            reports = self.detector.detect_all(str(source), modules=chosen, enable_figure_api=False, skip_checks=skip_checks)
            result = self.process_report(reports)
            if not result.get('success'):
                return result
            errors = [name for name, report in reports.items() if report.get('error')]
            if len(errors) == len(chosen):
                return self._format_response(False, message='所选英文检测模块均执行失败，没有完成格式验收；不会改用中文规则。', status_code=500)
            warnings = ['依据项目现有英文期刊模板检查，不代表任意期刊的官方投稿要求；本次不包含英文参考文献和目录检测。']
            unavailable = []
            if 'Title' in chosen and not self.detector.modules['Title'].SPACY_AVAILABLE:
                unavailable.append('Title.title_case')
                warnings.append('未加载spaCy英文模型，智能标题大小写检查未执行；报告中对应失败项属于依赖不可用，不代表论文标题错误。')
            if errors:
                warnings.append('以下模块执行失败，未计入已完成检查项：' + '、'.join(errors))
            result['data'].update(format_profile='english_journal', format_profile_label='英文期刊论文',
                template_snapshot=snapshot, module_errors=errors, unavailable_checks=unavailable,
                incomplete=bool(errors or unavailable), warnings=warnings)
            self._annotate(source, reports, annotate_dir, result['data'])
            text_result = self.generate_report(result)
            text = '检测类型：英文期刊论文\n' + '\n'.join(warnings) + '\n\n' + text_result['data']['report_text']
            text += '\n模板快照 SHA-256: ' + snapshot['sha256'] + '\n'
            folder = Path(reports_dir); folder.mkdir(parents=True, exist_ok=True)
            filename = datetime.now().strftime('%Y%m%d_%H%M%S') + '_' + uuid4().hex[:12] + '_english_format_report.txt'
            (folder / filename).write_text(text, encoding='utf-8')
            result['data'].update(report_saved=True, report_filename=filename, report_text=text,
                report_download_url='/api/paper-format/download-report/' + filename)
            result['message'] = '英文期刊格式检测已完成' if not result['data']['incomplete'] else '英文期刊检测部分完成，请核对执行警告'
            return result
        except Exception:
            logger.exception('English journal format adapter failed')
            return self._format_response(False, message='英文期刊检测未能完成，请查看后端日志；未改用中文检测器。', status_code=500)

    def _annotate(self, source, reports, folder, data):
        annotated = None
        try:
            issues = parse_issues_from_reports(reports)
            for issue in issues:
                module = issue['module']
                if module in {'Abstract', 'Keywords'} and issue['section'] in {'structure', 'paragraphs', 'format'}:
                    key = 'abstract_paragraph' if module == 'Abstract' else 'keywords_paragraph'
                    paragraph = reports[module].get('paragraphs', {}).get(key)
                    text = getattr(paragraph, 'text', '')
                    if re.match(r'^\s*' + module + r'\s*:', text, re.IGNORECASE):
                        issue.update(locate_method='text', locate_data=text)
            for index, table in enumerate(reports.get('Table', {}).get('tables', []), 1):
                messages = [str(message) for name in ('caption_format', 'table_style', 'table_alignment')
                    if not table.get(name, {}).get('ok', True) for message in table.get(name, {}).get('messages', [])]
                text = table.get('caption', {}).get('full_text')
                if messages and text:
                    issues.append({'module': 'Table', 'section': f'table_{index}', 'messages': messages,
                                   'locate_method': 'text', 'locate_data': text})
            if not issues:
                raise ValueError('No reliably anchored review comments.')
            Path(folder).mkdir(parents=True, exist_ok=True)
            annotated = create_document_copy(str(source), folder)
            if not annotated:
                raise ValueError('Could not create an annotation copy.')
            add_all_comments(str(source), annotated, issues)
            info = preserve_original_parts(str(source), annotated)
            if not info['added_comment_count']:
                raise ValueError('No added comments could be verified.')
            name = Path(annotated).name
            data.update(annotated_saved=True, annotated_filename=name, annotation_info=info,
                        annotated_download_url='/api/paper-format/download-annotated/' + name)
            if info['added_comment_count'] < len(issues):
                warning = '本次批注仅覆盖能可靠定位的问题，未定位内容仍保留在检测报告中。'
                data['annotation_warning'] = warning
                data['warnings'].append(warning)
        except Exception:
            logger.warning('English annotations unavailable; keeping the format report', exc_info=True)
            if annotated and Path(annotated).resolve() != source.resolve():
                Path(annotated).unlink(missing_ok=True)
            warning = '本次未能可靠生成批注，详细问题请查看检测报告；未修改原文档。'
            data.update(annotated_saved=False, annotation_warning=warning)
            data['warnings'].append(warning)
