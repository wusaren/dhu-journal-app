"""Build a bounded reading packet during the same Word traversal used by the report."""
import json
import os
import re
from collections import defaultdict
from urllib import request
from urllib.parse import urlsplit


_STOP = re.compile(r'^(?:致谢|参考文献|附录|声明|学位论文原创性声明|目录|references|appendix|acknowledg)', re.I)
_SIGNAL = re.compile(r'目的|目标|提出|旨在|评估|对比|基线|测得|测试|实验|验证|结果|表明|指标')
_GOAL_SECTION = re.compile(r'摘\s*要|绪论|引言|研究目标|研究目的|abstract|introduction', re.I)
_LABELS = {'supported': '正文支持', 'gap': '建议补核', 'uncertain': '证据不足'}


def advice_outline(saved):
    rows = ((saved.get('result') or {}).get('advice') or {}).get('outline') or []
    return [{'title': row['title'][:80], 'sections': [s['title'][:80] for s in row.get('children', [])[:8]],
             'reason': (row.get('points') or [''])[0][:180]} for row in rows[:12]]


class ReadingPacket:
    def __init__(self):
        self.outline, self.groups, self.path = [], defaultdict(list), {}
        self.total = 0
        self.limited = False

    def heading(self, level, title, index):
        self.path = {k: v for k, v in self.path.items() if k < level}
        self.path[level] = title[:100]
        if len(self.outline) < 100 and not self.excluded():
            self.outline.append({'level': level, 'title': title[:100], 'paragraph': index})
        elif not self.excluded():
            self.limited = True

    def excluded(self):
        return not self.path or any(_STOP.match(x.replace(' ', '')) for x in self.path.values())

    def body(self, index, text):
        if self.excluded() or len(text) < 6:
            return
        chapter = next(iter(self.path.values()))
        self.total += 1
        if chapter not in self.groups and len(self.groups) >= 60:
            self.limited = True
            return
        # Retain both early context and later results; do not use a document prefix.
        key = (bool(_SIGNAL.search(text)), bool(re.search(r'\d', text)), index)
        group = self.groups[chapter]
        group.append((key, {'id': f'P{index}', 'paragraph': index, 'chapter': chapter,
                            'section': list(self.path.values())[-1], 'text': text[:280]}))
        if len(text) > 280:
            self.limited = True
        if len(group) > 12:
            group.pop(min(range(1, len(group)), key=lambda i: group[i][0]))

    def build(self, advice):
        groups = [[row for _, row in sorted(group, key=lambda x: x[0], reverse=True)]
                  for group in self.groups.values()]
        selected = [group[i] for i in range(12) for group in groups if i < len(group)][:32]
        selected.sort(key=lambda x: x['paragraph'])
        goal_section = [p for p in selected if _GOAL_SECTION.search(p['section'])]
        goals = [p for p in goal_section if re.search('目标|旨在|目的|意在', p['text'])] or goal_section
        return {'outline': self.outline, 'paragraphs': selected,
                'goal_candidates': [p['id'] for p in goals],
                'sampled': self.limited or len(selected) < self.total, 'linked_outline': advice or []}


def core_review(packet):
    base = os.getenv('AGENT_CORE_URL', 'http://127.0.0.1:5055').rstrip('/')
    url = urlsplit(base)
    if (url.scheme != 'http' or url.hostname not in {'127.0.0.1', 'localhost', '::1'} or
            url.username or url.password or url.path or url.query or url.fragment):
        raise ValueError('Invalid Core address')
    req = request.Request(base + '/structure-review', data=json.dumps(packet, ensure_ascii=False).encode(),
                          headers={'Content-Type': 'application/json',
                                   'X-Agent-Internal-Token': os.getenv('AGENT_INTERNAL_TOKEN', 'dev-agent-internal-token')})
    budget = max(10, min(180, int(os.getenv('STRUCTURE_REVIEW_SECONDS', '40'))))
    with request.urlopen(req, timeout=budget + 12) as response:
        return json.loads(response.read(32769))


def evaluate(reader, advice=None, invoke=None):
    packet = reader.build(advice)
    body = {p['id']: p for p in packet['paragraphs']}
    result = {'state': 'insufficient', 'findings': [], 'sampled': packet['sampled'],
              'paragraph_count': len(body), 'linked_advice': bool(advice)}
    if len(body) < 2:
        return result
    try:
        response = (invoke or core_review)(packet)
        if not isinstance(response, dict) or set(response) != {'arrangement', 'validation'}:
            raise ValueError('Invalid findings')
        checked = []
        arrangements = response['arrangement']
        if isinstance(arrangements, dict):  # Core may be restarted separately from Flask.
            arrangements = [arrangements]
        if not isinstance(arrangements, list) or not 1 <= len(arrangements) <= 8:
            raise ValueError('Invalid work checks')
        for axis, row in [*(('arrangement', r) for r in arrangements), ('validation', response['validation'])]:
            topic, judgement, reason, ids = (row[k] for k in ('topic', 'status', 'reason', 'evidence'))
            minimum = 0 if judgement == 'uncertain' else 1 if axis == 'arrangement' else 2
            if (judgement not in _LABELS or not isinstance(topic, str) or not 1 <= len(topic.strip()) <= 100
                    or not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500
                    or not isinstance(ids, list) or not minimum <= len(ids) <= 5 or len(set(ids)) != len(ids)
                    or any(i not in body for i in ids)):
                raise ValueError('Unresolved evidence')
            if axis == 'validation' and judgement != 'uncertain':
                goals = set(packet['goal_candidates'])
                if goals and (not goals.intersection(ids) or not set(ids).difference(goals)):
                    raise ValueError('Missing goal or independent observations')
            checked.append({'axis': axis, 'topic': topic, 'status': judgement, 'label': _LABELS[judgement], 'reason': reason,
                            'evidence': [body[i] for i in ids]})
        return {**result, 'state': 'reviewed', 'findings': checked}
    except (ValueError, TypeError, KeyError, OSError):
        return {**result, 'state': 'unavailable'}
