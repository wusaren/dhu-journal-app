"""Match stated work to navigable sections, without forwarding local papers to the generator."""
import re

from services.paper_writing_guide import original_sections
from services.outline_evidence_rules import prose_ranges


from agent.writing_work_language import ROLES, affirmative_parts, completed_roles

BAD_HEADING = re.compile(r'(?:[.．…·]\s*){3,}|[，。；]|^0\.\d|研究现状|相关工作|经典方法|基本原理|未来工作|展望|本章(?:主要|介绍|总结)')


def match_work_sections(detail, roles, outcome):
    if not roles:
        return []
    chunks = {row['citation_id']: row['text'] for row in detail['chunks']}
    sections = original_sections(detail, outcome)
    matches = []
    for section in sections:
        heading = section['title']
        if BAD_HEADING.search(heading):
            continue
        _, _, body = chunks[section['citation_id']].partition('\n')
        body = body[:1100]
        if sum(c.isalnum() for c in body) < 24:
            continue
        prose = [part for lo, hi in prose_ranges(body) for line in body[lo:hi].splitlines()
                 if not re.search(r'(?:[.．…·]\s*){3,}', line) for part in affirmative_parts(line)
                 if sum(c.isalnum() for c in part) >= 8]
        for label, kinds, pattern in ROLES:
            if label not in roles or section['kind'] not in kinds:
                continue
            # A heading or TOC entry is not evidence without supporting prose.
            if any(pattern.search(part) for part in prose):
                matches.append((not bool(pattern.search(heading)), roles.index(label), {
                    'aspect': label, 'title': heading, 'location': section['location'], 'citation_id': section['citation_id']}))
    used_aspects, used_titles, selected = set(), set(), []
    for _, _, row in sorted(matches, key=lambda item: item[:2]):
        if row['aspect'] not in used_aspects and row['title'] not in used_titles:
            selected.append(row)
            used_aspects.add(row['aspect'])
            used_titles.add(row['title'])
            if len(selected) == 3:
                break
    return selected
