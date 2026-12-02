"""Explicitly requested, bounded embeddings through the installed Jiuwen SDK."""

import asyncio
import math
import os
import ssl
from urllib.parse import urlsplit


def validate_texts(payload):
    if not isinstance(payload, dict) or set(payload) != {'texts'}:
        raise ValueError('Invalid embedding payload')
    texts = payload['texts']
    if (not isinstance(texts, list) or not 1 <= len(texts) <= 129
            or any(not isinstance(t, str) or not t.strip() or len(t) > 1800 or '\x00' in t for t in texts)
            or sum(len(t) for t in texts) > 185000):
        raise ValueError('Invalid embedding texts')
    return texts


async def run_embeddings(payload):
    texts = validate_texts(payload)
    from openjiuwen.core.foundation.store.base_embedding import EmbeddingConfig
    from openjiuwen.core.retrieval.embedding.openai_embedding import OpenAIEmbedding
    import certifi

    key = os.getenv('EMBEDDING_API_KEY') or os.getenv('DASHSCOPE_API_KEY') or os.getenv('BAILIAN_API_KEY') or os.getenv('API_KEY')
    base = os.getenv('EMBEDDING_API_BASE') or os.getenv('API_BASE', 'https://dashscope.aliyuncs.com/compatible-mode/v1')
    target = urlsplit(base)
    model = os.getenv('EMBEDDING_MODEL', 'text-embedding-v4')
    if not key or target.scheme != 'https' or not target.hostname or target.username or target.password or target.query or target.fragment:
        raise RuntimeError('Embedding configuration unavailable')
    context = ssl.create_default_context(cafile=os.getenv('AGENT_SSL_CERT') or certifi.where())
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    embedder = OpenAIEmbedding(EmbeddingConfig(model_name=model, base_url=base, api_key=key),
        timeout=30, max_retries=1, max_batch_size=8, max_concurrent=1, dimension=1024, verify=context)
    # This SDK counts outer attempts, whereas the nested OpenAI clients count retries.
    embedder.client.max_retries = 0
    embedder.async_client.max_retries = 0
    try:
        vectors = await asyncio.wait_for(embedder.embed_documents(texts, encoding_format='float'), timeout=45)
        if (len(vectors) != len(texts) or any(len(v) != 1024 or any(type(n) not in (int, float)
                or not math.isfinite(n) for n in v) for v in vectors)):
            raise ValueError('Invalid embedding response')
        return {'success': True, 'executed_by': 'jiuwen_embedding', 'model': model, 'dimension': 1024, 'vectors': vectors}
    finally:
        try:
            await embedder.async_client.close()
        finally:
            embedder.client.close()
