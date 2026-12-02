"""Exercise the real SDK adapter with a fake HTTP boundary, never using provider credentials."""

import asyncio
import json
import os
from http.server import ThreadingHTTPServer
import threading
from urllib import error, request
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from agent.embedding_core import run_embeddings, validate_texts
from agent_core_service import AgentCoreHandler
from services.paper_embedding_service import call_embedding_core


class EmbeddingCoreTests(unittest.TestCase):
    def test_text_bounds(self):
        for payload in ({}, {'texts': []}, {'texts': ['']}, {'texts': ['x' * 1801]}, {'texts': ['x'] * 130}, {'texts': ['x'], 'api_key': 'not accepted'}):
            with self.assertRaises(ValueError): validate_texts(payload)
        self.assertEqual(validate_texts({'texts': ['人工段落']}), ['人工段落'])

    def test_adapter_uses_jiuwen_once_without_dimension_probe(self):
        embedder = MagicMock()
        embedder.embed_documents = AsyncMock(return_value=[[1.] * 1024])
        embedder.async_client.close = AsyncMock()
        with patch.dict(os.environ, {'EMBEDDING_API_KEY': 'artificial-offline-marker', 'EMBEDDING_API_BASE': 'https://example.invalid/v1'}), \
                patch('openjiuwen.core.retrieval.embedding.openai_embedding.OpenAIEmbedding', return_value=embedder) as sdk:
            result = asyncio.run(run_embeddings({'texts': ['人工验证文本']}))
        self.assertEqual(result['executed_by'], 'jiuwen_embedding')
        self.assertEqual(sdk.call_args.kwargs['max_retries'], 1)
        self.assertEqual(sdk.call_args.kwargs['max_concurrent'], 1)
        self.assertEqual(embedder.async_client.max_retries, 0)
        embedder.embed_documents.assert_awaited_once_with(['人工验证文本'], encoding_format='float')
        embedder.async_client.close.assert_awaited_once(); embedder.client.close.assert_called_once()

    def test_close_after_failure_and_no_invalid_response(self):
        embedder = MagicMock(); embedder.embed_documents = AsyncMock(return_value=[[1., 2.]])
        embedder.async_client.close = AsyncMock()
        with patch.dict(os.environ, {'EMBEDDING_API_KEY': 'artificial-offline-marker', 'EMBEDDING_API_BASE': 'https://example.invalid/v1'}), \
                patch('openjiuwen.core.retrieval.embedding.openai_embedding.OpenAIEmbedding', return_value=embedder):
            with self.assertRaises(ValueError): asyncio.run(run_embeddings({'texts': ['人工验证文本']}))
        embedder.async_client.close.assert_awaited_once(); embedder.client.close.assert_called_once()

    def test_protected_http_bridge_and_bounded_requests(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), AgentCoreHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        base = 'http://127.0.0.1:' + str(server.server_port)
        fake = {'success': True, 'executed_by': 'jiuwen_embedding', 'model': 'artificial', 'dimension': 3, 'vectors': [[1., .2, .1]]}
        try:
            with patch.dict(os.environ, {'AGENT_CORE_URL': base, 'AGENT_INTERNAL_TOKEN': 'artificial-internal-marker'}), \
                    patch('agent.embedding_core.run_embeddings', new=AsyncMock(return_value=fake)) as model:
                self.assertEqual(call_embedding_core(['人工片段']), fake)
                model.assert_awaited_once_with({'texts': ['人工片段']})
                req = request.Request(base + '/text-embeddings', data=b'{}', headers={'Content-Type': 'application/json'})
                with self.assertRaises(error.HTTPError) as response:
                    request.urlopen(req, timeout=5)
                self.assertEqual(response.exception.code, 403); response.exception.close()
                oversized = request.Request(base + '/text-embeddings', data=b'{}',
                    headers={'X-Agent-Internal-Token': 'artificial-internal-marker', 'Content-Length': str(1024 * 1024 + 1)})
                with self.assertRaises(error.HTTPError) as response:
                    request.urlopen(oversized, timeout=5)
                self.assertEqual(response.exception.code, 413); response.exception.close()
                self.assertEqual(model.await_count, 1)
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=5)


if __name__ == '__main__':
    unittest.main()
