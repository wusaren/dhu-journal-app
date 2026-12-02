"""Retrieve short, locatable prose from already verified reference papers."""

from dataclasses import dataclass
from pathlib import Path
import re

from flask import current_app

from services.local_paper_embeddings import (
    DIMENSION, QUERY_PREFIX, LocalIndexUnavailable, active_pdfs, configured_index_model, encode_local, load_index_file,
)
from services.outline_evidence_rules import prose_ranges
from services.outline_evidence_windows import WORKFLOW_EVIDENCE_LIMIT, prose_windows
from services.paper_reference_index import reviewable_passage
from services.paper_writing_guide import CHAPTER_PREVIEW, CONTENTS_LINE, SECTION_RULES
from services.writing_evidence import LOCATION, NON_EVIDENCE, compile_alias, supported_alias, tidy
from services.writing_resource_matches import paper_topic_clues, supports_paper_topic


BODY_INDEX_FILENAME = 'reference_body_semantic_local.npz'
BODY_RECIPE = 'bge-zh-writing-body-v1'
STRUCTURE_CUE = re.compile(r'本(?:文|章|节)|首先|随后|最后|分为|划分|小结|'
                           r'\b(?:this (?:section|chapter)|we (?:first|then|report|compare)|first,|finally,)\b', re.I)
FOCUS = tuple((kind, re.compile(pattern, re.I)) for kind, pattern in (
    ('implementation', r'系统|部署|架构|模块|接口|数据流|功能|system|implementation|deploy'),
    ('evaluation', r'实验|测试|评估|验证|消融|对照|评测|指标|experiment|evaluation|validation|metrics|test'),
    ('method', r'算法|方法|模型|训练|数据预处理|method|algorithm|model|training'),
    ('background', r'背景|动机|绪论|现状|不足|background|introduction|motivation'),
))


@dataclass(frozen=True)
class BodyBlock:
    citation_id: str
    title: str
    kind: str
    text: str


def body_blocks(paper_id, chunks):
    front_pages = 0 if paper_id.startswith('open-cs-') else 3
    for row in chunks:
        section = row['section']
        location = LOCATION.search(section)
        if not location or int(location[1]) <= front_pages or not reviewable_passage(section):
            continue
        title = section[:location.start()]
        label = tidy(title).casefold()
        if label.replace(' ', '').startswith((*NON_EVIDENCE, '摘要', 'abstract')) or CONTENTS_LINE.search(title) or CHAPTER_PREVIEW.match(title):
            continue
        kind = next((kind for kind, rule in SECTION_RULES if rule.search(label)), None)
        if kind is None:
            continue
        text = row['text']
        first, _, rest = text.partition('\n')
        if tidy(first) == tidy(title):
            text = rest
        if sum(bool(CONTENTS_LINE.search(line)) for line in text.splitlines()[:12]) >= 2:
            continue
        if sum(char.isalnum() for char in text) >= 35:
            yield BodyBlock(row['citation_id'], title, kind, text)


def build_body_corpus(store, encoder):
    documents, texts = {}, []
    for key, active in active_pdfs(store).items():
        detail = store.get(1, key, expected=active['sha256'])
        chunks = list(body_blocks(key, detail['chunks']))
        if not chunks:
            continue
        # Keep proven source identity and index each eligible block once, without joining unrelated excerpts.
        title_at = len(texts)
        texts.append(active['title'])
        texts.extend(f'{item.title}\n{tidy(item.text)[:900]}' for item in chunks)
        documents[key] = {**active, 'title_at': title_at, 'windows': list(range(title_at + 1, len(texts))),
                          'citations': [item.citation_id for item in chunks]}
    if not texts:
        raise LocalIndexUnavailable('no_body_blocks')
    vectors = encoder.encode(texts)
    if vectors.shape != (len(texts), DIMENSION):
        raise ValueError('Unexpected body evidence vector shape.')
    return documents, vectors


def body_relevance_scores(database, references, query):
    if current_app.config.get('LOCAL_PAPER_SEMANTIC_ENABLED', True) is not True:
        return {}
    path = Path(current_app.config.get('LOCAL_PAPER_BODY_SEMANTIC_INDEX', database.parent / BODY_INDEX_FILENAME))
    data, vectors = load_index_file(path, recipe=BODY_RECIPE)
    documents = data['documents']
    rows = [documents[key] for key, digest in references.items()
            if key in documents and documents[key]['sha256'] == digest]
    if not rows:
        return {}
    model_dir, stamp = configured_index_model(data)
    indices = [i for row in rows for i in row['windows']]
    scores = encode_local(model_dir, stamp, [QUERY_PREFIX + tidy(query)])[0] @ vectors[indices].T
    return {key: float(score) for key, score in zip((key for row in rows for key in row['citations']), scores)}


def rank_body_excerpts(paper, chunks, fields, scores):
    supported = [row for row in paper['checks'] if row['status'] == 'supported' and row['mode'] != 'excluded']
    checked = {row['citation_id'] for row in supported if row.get('citation_id')}
    aliases = [(term, *compile_alias(term)) for term in dict.fromkeys(row['matched_term'] for row in supported if row.get('matched_term'))]
    topics = [paper_topic_clues(fields[key]) for key in ('title', 'direction') if fields.get(key)]
    work = [paper_topic_clues(fields[key][:800]) for key in ('requirements', 'completed_work') if fields.get(key)]
    question = fields.get('requirements', '')
    focus = {kind for kind, rule in FOCUS if rule.search(question)}
    ranked = []
    for block in body_blocks(paper['resource_id'], chunks):
        semantic = scores.get(block.citation_id, 0.)
        for start, _, quote in prose_windows(block.text, list(prose_ranges(block.text)), WORKFLOW_EVIDENCE_LIMIT):
            if sum(char.isalnum() for char in quote) < 35:
                continue
            normalized = tidy(quote)
            topic_hit = (any(supports_paper_topic(normalized, clues) for clues in topics)
                         or bool(aliases and supported_alias(normalized.casefold(), aliases)))
            work_hits = sum(supports_paper_topic(normalized, clues) for clues in work)
            confirmed = block.citation_id in checked
            structural = bool(STRUCTURE_CUE.search(normalized))
            focused = block.kind in focus
            if not (topic_hit or (focused and structural and (work_hits or semantic >= .57))):
                continue
            # Use semantics to rank established candidates, not as proof by itself.
            score = 3 * focused + 2 * topic_hit + confirmed + structural + work_hits + min(.8, semantic)
            ranked.append((-score, block.citation_id, start, block, quote))
    chosen, sections, covered = [], set(), set()
    ordered = sorted(ranked, key=lambda row: row[:3])
    for _, _, _, block, quote in ordered:
        if (focus and block.kind not in focus) or block.kind in covered:
            continue
        chosen.append((block.citation_id, quote))
        sections.add(block.title)
        covered.add(block.kind)
        if len(chosen) == 2:
            return chosen
    for _, _, _, block, quote in ordered:
        if block.title in sections:
            continue
        chosen.append((block.citation_id, quote))
        sections.add(block.title)
        if len(chosen) == 2:
            break
    return chosen
