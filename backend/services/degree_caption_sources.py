"""Resolve reviewed clauses by immutable source version, never by keyword ranking."""
from flask import current_app, has_app_context

from agent.knowledge_search import PaperKnowledge, citation_id


def report_groups(module, report):
    prefix = '图题' if module == 'Figure' else '表题'
    for key, detail, label in ((f'school_{module.lower()}_rule', 'school_rule', '位置'),
                               ('school_caption_typography', 'school_caption_typography', '排版')):
        school = report.get(key) or {}
        if school.get('checks'):
            yield detail, prefix + label, school


def resolve_sources(pins, knowledge=None):
    if knowledge is None:
        root = current_app.config.get('AGENT_KNOWLEDGE_DIR') if has_app_context() else None
        knowledge = PaperKnowledge(root)
    sources = []
    for resource, sha, key, quote in pins:
        e = knowledge.excerpt(key)
        if (e['resource_id'] != resource or e['sha256'] != sha or e['citation_id'] != key
                or citation_id(sha, e['section'], e['excerpt']) != key or quote not in e['excerpt']):
            raise ValueError('source changed')
        sources.append({**{k: e[k] for k in ('resource_id', 'sha256', 'citation_id', 'title', 'section', 'version')},
                        'quote': quote})
    return sources
