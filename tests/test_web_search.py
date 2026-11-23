from __future__ import annotations

import asyncio
from pathlib import Path
import threading
import unittest
from unittest.mock import Mock, patch

import requests
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.capabilities.web_search.handler import handle
from app.capabilities.web_search.web_client import call_web_tool
from app.registry.loader import CapabilityRegistryLoader
from app.schemas.common import CapabilityExecutionError


class WebSearchTests(unittest.TestCase):
    def test_chat_model_url_does_not_redirect_search_or_fetch(self):
        values = {'DEEPSEEK_API_KEY': 'test-key', 'DEEPSEEK_BASE_URL': 'http://127.0.0.1:18888/v1'}
        response = Mock(ok=True, status_code=200)
        response.json.return_value = {'results': []}
        with patch('app.capabilities.web_search.web_client.get_config_value', side_effect=lambda name, default='': values.get(name, default)) as config, patch('app.capabilities.web_search.web_client.requests.post', return_value=response) as post:
            call_web_tool('search', {'query': 'test'})
            call_web_tool('fetch', {'url': 'https://example.com'})
        self.assertEqual([call.args[0] for call in post.call_args_list], [
            'https://api.deepseek.com/v1/tools/search',
            'https://api.deepseek.com/v1/tools/fetch',
        ])
        self.assertNotIn('DEEPSEEK_BASE_URL', [call.args[0] for call in config.call_args_list])

    def test_explicit_search_url_is_shared_by_search_and_fetch(self):
        values = {'DEEPSEEK_API_KEY': 'test-key', 'DEEPSEEK_BASE_URL': 'http://127.0.0.1:18888/v1', 'DEEPSEEK_SEARCH_BASE_URL': 'https://search.example.test/'}
        response = Mock(ok=True, status_code=200)
        response.json.return_value = {}
        with patch('app.capabilities.web_search.web_client.get_config_value', side_effect=lambda name, default='': values.get(name, default)), patch('app.capabilities.web_search.web_client.requests.post', return_value=response) as post:
            call_web_tool('search', {'query': 'test'})
            call_web_tool('fetch', {'url': 'https://example.com'})
        self.assertEqual([call.args[0] for call in post.call_args_list], [
            'https://search.example.test/v1/tools/search',
            'https://search.example.test/v1/tools/fetch',
        ])

    def test_client_sends_options_and_keeps_raw_results(self):
        item = {'query': 'site:example.com 测试', 'count': 3, 'need_content': True}
        data = {'results': [{'title': '标题', 'content': '完整正文', 'extra': 42}]}
        response = Mock(ok=True, status_code=200)
        response.json.return_value = data
        with patch('app.capabilities.web_search.web_client.get_config_value', side_effect=lambda name, default='': 'test-key' if name == 'DEEPSEEK_API_KEY' else default), patch('app.capabilities.web_search.web_client.requests.post', return_value=response) as post:
            self.assertEqual(call_web_tool('search', item), data)
        self.assertEqual(post.call_args.args[0], 'https://api.deepseek.com/v1/tools/search')
        self.assertEqual(post.call_args.kwargs['json'], item)
        self.assertEqual(post.call_args.kwargs['headers']['Authorization'], 'Bearer test-key')
        self.assertEqual(post.call_count, 1)

    def test_http_failure_is_preserved_without_retry(self):
        body = {'error': {'code': 'rate_limit', 'message': 'too many requests'}}
        response = Mock(ok=False, status_code=429)
        response.json.return_value = body
        with patch('app.capabilities.web_search.web_client.get_config_value', return_value='test'), patch('app.capabilities.web_search.web_client.requests.post', return_value=response) as post:
            with self.assertRaises(CapabilityExecutionError) as caught:
                call_web_tool('fetch', {'url': 'https://example.com'})
        self.assertEqual(caught.exception.upstream_body, body)
        self.assertEqual(caught.exception.code, 'upstream_http_429')
        self.assertEqual(post.call_count, 1)

    def test_transport_error_and_missing_key(self):
        with patch('app.capabilities.web_search.web_client.get_config_value', return_value=''):
            with self.assertRaises(CapabilityExecutionError) as caught:
                call_web_tool('search', {'query': 'test'})
        self.assertEqual(caught.exception.code, 'missing_configuration')
        with patch('app.capabilities.web_search.web_client.get_config_value', return_value='test'), patch('app.capabilities.web_search.web_client.requests.post', side_effect=requests.Timeout('timeout')) as post:
            with self.assertRaises(CapabilityExecutionError) as caught:
                call_web_tool('search', {'query': 'test'})
        self.assertEqual(caught.exception.code, 'upstream_request_error')
        self.assertEqual(post.call_count, 1)

    def test_parallel_calls_keep_input_order_and_partial_errors(self):
        barrier = threading.Barrier(3, timeout=3)
        def upstream(action, item):
            barrier.wait()
            if item['query'] == 'bad':
                raise CapabilityExecutionError(code='upstream_http_400', message='invalid query')
            return {'results': []}
        items = [{'query': 'first'}, {'query': 'bad'}, {'query': 'last'}]
        with patch('app.capabilities.web_search.handler.call_web_tool', side_effect=upstream) as call:
            result = asyncio.run(handle({'action': 'search', 'items': items}, {}))
        self.assertEqual(call.call_count, 3)
        self.assertEqual([r['input'] for r in result['results']], items)
        self.assertEqual([r['index'] for r in result['results']], [0, 1, 2])
        self.assertEqual((result['success_count'], result['failure_count']), (2, 1))
        self.assertEqual(result['results'][1]['error']['code'], 'upstream_http_400')
        self.assertEqual(result['results'][0]['data'], {'results': []})

    def test_all_failed_batch_keeps_every_error(self):
        with patch('app.capabilities.web_search.handler.call_web_tool', side_effect=CapabilityExecutionError(code='upstream_http_404', message='not found')):
            result = asyncio.run(handle({'action': 'fetch', 'items': [{'url': 'https://a.example'}, {'url': 'https://b.example'}]}, {}))
        self.assertEqual((result['success_count'], result['failure_count']), (0, 2))
        self.assertEqual(len(result['results']), 2)
        self.assertIn('失败 2 项', result['summary'])

    def test_registered_route_preserves_markdown(self):
        root = Path(__file__).resolve().parents[1] / 'app' / 'capabilities'
        loader = CapabilityRegistryLoader(capabilities_dir=root)
        body = {'title': '标题', 'content': '# 完整正文\n\n' + ('内容' * 10000)}
        with patch('app.capabilities.web_search.web_client.call_web_tool', return_value=body):
            definitions = [d for d in loader.load_definitions() if d.manifest.name == 'web_search']
        self.assertEqual(len(definitions), 1)
        app = FastAPI()
        loader.register_routes(app=app, definitions=definitions)
        response = TestClient(app).post('/capabilities/web_search', json={'input': {'action': 'fetch', 'items': [{'url': 'https://example.com'}]}, 'context': {'request_id': 'test'}})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['data']['results'][0]['data'], body)
        self.assertNotIn('content', response.json()['data']['control_results'][0])


if __name__ == '__main__':
    unittest.main()
