"""Produce an isolated single-paper PDF only after checking its physical range."""

from contextlib import contextmanager
from io import BytesIO
import unicodedata

from models import Journal, Paper
from agent.existing_files import pdf_path


def _compact(value):
    return ''.join(c for c in unicodedata.normalize('NFKC', value or '').casefold() if c.isalnum())


def _paper_range(owner, reference, path, reader):
    paper = Paper.query.join(Journal, Paper.journal_id == Journal.id).filter(
        Paper.id == reference['file_id'], Journal.created_by == int(owner)).first()
    if not paper:
        raise ValueError('论文不存在或无权访问。')
    peers = []
    for row in Paper.query.filter_by(journal_id=paper.journal_id).order_by(Paper.page_start, Paper.id).all():
        try:
            if pdf_path(row.file_path) == path:
                peers.append(row)
        except ValueError:
            continue
    error = '无法核实这篇论文在原PDF中的单篇页范围，请上传单篇PDF；不会提交整期文件。'
    count = len(reader.pages)
    offset, selected = 0, None
    for index, row in enumerate(peers):
        if (not row.pdf_pages or row.pdf_pages <= 0 or row.page_end is None
                or row.page_end - row.page_start + 1 != row.pdf_pages
                or (index and row.page_start != peers[index - 1].page_end + 1)):
            raise ValueError(error)
        if row.id == paper.id:
            selected = (offset, offset + row.pdf_pages)
        offset += row.pdf_pages
    if selected is None or offset != count or count == 0:
        raise ValueError(error)
    if len(peers) > 1:
        # Printed journal page numbers are not assumed to be PDF page indices.
        title = _compact(paper.title)
        text = _compact(reader.pages[selected[0]].extract_text())
        if len(title) < 12 or title[:48] not in text:
            raise ValueError(error)
    return selected


@contextmanager
def selected_pdf_stream(owner, reference, path):
    with path.open('rb') as stream:
        if reference['selection_source'] != 'pdf_paper':
            yield stream
            return
        if path.stat().st_size > 30 * 1024 * 1024:
            raise ValueError('PDF原件超过30MB，请上传单篇PDF。')
        try:
            from PyPDF2 import PdfReader, PdfWriter
            reader = PdfReader(stream)
            if reader.is_encrypted:
                raise ValueError('该PDF已加密，请上传未加密的单篇PDF。')
            start, end = _paper_range(owner, reference, path, reader)
            writer = PdfWriter()
            for index in range(start, end):
                writer.add_page(reader.pages[index])
            output = BytesIO()
            writer.write(output)
            output.seek(0)
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError('无法读取或核实单篇PDF，请重新上传单篇原文件。') from exc
        try:
            yield output
        finally:
            output.close()
