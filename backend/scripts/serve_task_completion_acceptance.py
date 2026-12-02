"""Isolated task UI acceptance, using artificial originals and scripted external adapters."""

import argparse
import os
from pathlib import Path
from io import BytesIO
from docx import Document
from werkzeug.datastructures import FileStorage

from serve_agent_acceptance import create_app
from serve_upgrade_acceptance import install_scripted_adapters
from serve_knowledge_capture import local_connections_only


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args()
    root = args.output_dir.resolve()
    os.environ.update(DASHSCOPE_API_KEY='offline-scripted-model-only',
        FLASK_AGENT_BASE_URL='http://127.0.0.1:5060', AGENT_INTERNAL_TOKEN='task-completion-acceptance-only')
    app = create_app(root, 'http://127.0.0.1:5175')
    app.config.update(UPLOAD_FOLDER=str(root / 'pdf_originals'), AGENT_WORK_FOLDER=str(root / 'work'))
    from models import FileUpload, Journal, Paper, Role, User, db
    from blueprints.papers import papers_bp
    from reportlab.pdfgen.canvas import Canvas
    from services.word_file_service import save_word_file
    app.register_blueprint(papers_bp)
    with app.app_context():
        user = User.query.filter_by(username='acceptance_secretary').one()
        user.roles.append(Role(name='editor'))
        owner = user.id
        folder = root / 'pdf_originals'; folder.mkdir()
        pdf = folder / 'artificial-journal.pdf'
        titles = ['Artificial Journal Paper About Reliable Agents', 'Artificial Journal Paper About Local Testing']
        canvas = Canvas(str(pdf))
        for title in titles:
            canvas.drawString(40, 760, title)
            canvas.showPage()
        canvas.save()
        journal = Journal(title='人工验收期刊', issue='offline-1', created_by=owner)
        db.session.add(journal); db.session.flush()
        db.session.add(FileUpload(journal_id=journal.id, original_filename='人工期刊论文.pdf',
            stored_filename=pdf.name, file_type='pdf', upload_path=str(pdf), upload_status='completed'))
        for index, title in enumerate(titles, 1):
            db.session.add(Paper(journal_id=journal.id, title=title, authors='Artificial author',
                first_author='Artificial', manuscript_id=f'offline-{index}', page_start=index,
                page_end=index, pdf_pages=1, issue='offline-1', file_path=str(pdf)))
        document = Document()
        document.add_paragraph('人工任务补充验收论文')
        document.add_paragraph('摘 要')
        document.add_paragraph('这是一份人工创建的验收论文，不包含真实论文内容。' * 20)
        stream = BytesIO(); document.save(stream); stream.seek(0)
        save_word_file(FileStorage(stream, filename='人工任务验收论文.docx'))
        db.session.commit()
    install_scripted_adapters()
    local_connections_only()
    print('OFFLINE: real routes/Core/local detector; artificial originals; scripted model/MinerU; loopback only.', flush=True)
    app.run(host='127.0.0.1', port=5060, threaded=True, use_reloader=False)


if __name__ == '__main__':
    main()
