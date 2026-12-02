"""Collect recent, attributed CC BY papers from official ACL proceedings."""

import argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from itertools import islice
import json
from pathlib import Path
import re
from time import sleep
from urllib.request import Request, urlopen
from xml.etree import ElementTree


METADATA = 'https://raw.githubusercontent.com/acl-org/acl-anthology/master/data/xml/'
ACL = 'https://aclanthology.org/'
COLLECTIONS = (
    ('2025.acl', 'long', 'ACL 2025'),
    ('2025.emnlp', 'main', 'EMNLP 2025'),
    ('2025.acl', 'industry', 'ACL 2025 Industry Track'),
)
TOPICS = (
    ('信息检索与知识增强', r'retrieval|grounded|question answering|knowledge graph|knowledge base'),
    ('代码与软件工程', r'\bcode\b|programming|software|repository|debugging|code generation'),
    ('多模态与视觉语言', r'vision|multimodal|document understanding|image|speech'),
    ('模型效率与部署', r'efficien|distill|quantiz|inference|decoding|deployment|compression'),
    ('语言模型评估', r'evaluation|benchmark|factual|hallucination|robustness'),
    ('智能体与应用系统', r'agent|assistant|tool use|workflow|recommendation|industry|e-commerce'),
)


def download(url, limit):
    with urlopen(Request(url, headers={'User-Agent': 'University writing reference catalog (CC BY attribution)'}), timeout=30) as response:
        if not (response.url.startswith(METADATA) or response.url.startswith(ACL)):
            raise ValueError('Unexpected source redirect')
        body = response.read(limit + 1)
    if len(body) > limit:
        raise ValueError('Source exceeds its size limit')
    return body


def clean(node):
    return ' '.join(''.join(node.itertext()).split()) if node is not None else ''


def candidates():
    collections, groups, used = {}, {}, set()
    for collection, volume, venue in COLLECTIONS:
        if collection not in collections:
            collections[collection] = ElementTree.fromstring(download(METADATA + collection + '.xml', 20 * 1024 * 1024))
        data = next(node for node in collections[collection].findall('volume') if node.get('id') == volume)
        by_topic = {topic: deque() for topic, _ in TOPICS}
        for paper in data.findall('paper'):
            title = clean(paper.find('title'))
            identifier = f"{collection}-{volume}.{paper.get('id', '')}"
            authors = [' '.join(filter(None, (clean(node.find('first')), clean(node.find('last'))))) for node in paper.findall('author')]
            if (not re.fullmatch(r'2025\.(?:acl-(?:long|industry)|emnlp-main)\.[1-9]\d*', identifier)
                    or not title or len(title) > 200 or not authors or not all(authors)
                    or not clean(paper.find('abstract')) or paper.get('withdrawn')
                    or paper.find('retraction') is not None or paper.find('withdrawal') is not None
                    or re.search(r'\b(?:backdoor|jailbreak|exploit|malware|malcode|offensive|retracted|withdrawn)\b', title, re.I)):
                continue
            for topic, pattern in TOPICS:
                if re.search(pattern, title, re.I):
                    by_topic[topic].append({
                        'id': 'open-cs-' + identifier, 'title': title, 'authors': authors, 'author': authors[0],
                        'filename': identifier + '.pdf', 'discipline': topic, 'year': 2025, 'venue': venue,
                        'publication_type': 'conference', 'source_url': ACL + identifier + '/',
                        'pdf_url': ACL + identifier + '.pdf', 'license': 'CC BY 4.0',
                        'license_url': 'https://creativecommons.org/licenses/by/4.0/',
                        'license_policy_url': ACL + 'faq/copyright/',
                    })
                    break
        groups.update({(topic, volume): records for topic, records in by_topic.items()})
    while any(groups.values()):
        for queue in groups.values():
            if queue:
                row = queue.popleft()
                key = row['title'].casefold()
                if key not in used:
                    used.add(key)
                    yield row


def fetch(row, folder):
    path = folder / row['filename']
    if path.is_file():
        with path.open('rb') as stream:
            if stream.read(5) == b'%PDF-':
                return row
    sleep(0.5)
    try:
        pdf = download(row['pdf_url'], 20 * 1024 * 1024)
        if not pdf.startswith(b'%PDF-'):
            raise ValueError('Not a PDF')
        temporary = path.with_suffix('.part')
        temporary.write_bytes(pdf)
        temporary.replace(path)
        return row
    except (ValueError, OSError) as exc:
        print(f"Skipped {row['id']}: {type(exc).__name__}", flush=True)
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--limit', type=int, default=105, choices=range(1, 121), metavar='1-120')
    args = parser.parse_args()
    rows = list(islice(candidates(), args.limit))
    args.output.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = [result for result in pool.map(lambda row: fetch(row, args.output), rows) if result]
    (args.output / 'manifest.json').write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f"Downloaded {len(results)} of {len(rows)} from official proceedings", flush=True)


if __name__ == '__main__':
    main()
