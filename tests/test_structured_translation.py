import unittest
import json
from unittest.mock import patch
import translator

class StructuredTranslation(unittest.TestCase):
    def test_api_protocols_and_credentials(self):
        replies = {
            'chat': {'choices': [{'message': {'content': '["你好"]'}}]},
            'responses': {'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': '["你好"]'}]}]},
            'anthropic': {'content': [{'type': 'text', 'text': '["你好"]'}]},
            'gemini': {'candidates': [{'content': {'parts': [{'text': '["你好"]'}]}}]},
        }
        for protocol, reply in replies.items():
            with self.subTest(protocol=protocol), patch('urllib.request.build_opener') as network:
                network.return_value.open.return_value.__enter__.return_value.read.return_value = json.dumps(reply).encode()
                cfg = {'translation_provider': 'custom', 'translation_protocol': protocol,
                       'translation_base_url': 'https://example.test/v1',
                       'translation_model': 'example-model', 'translation_api_key': 'test-only-token'}
                self.assertEqual(translator.translate('Hello', cfg=cfg, strict=True), '你好')
                req = network.return_value.open.call_args.args[0]
                self.assertNotIn('test-only-token', req.full_url)
                payload = json.loads(req.data)
                self.assertNotIn('test-only-token', json.dumps(payload))
                if protocol == 'gemini':
                    self.assertEqual(payload['generationConfig']['maxOutputTokens'], 4096)
                else:
                    self.assertEqual(payload['max_tokens'], 4096)
                expected = {'chat': '/chat/completions', 'responses': '/responses',
                            'anthropic': '/messages', 'gemini': '/models/example-model:generateContent'}[protocol]
                self.assertTrue(req.full_url.endswith(expected), req.full_url)
                handler = network.call_args.args[0]
                self.assertIsNone(handler.redirect_request(req, None, 302, '', {}, 'https://other.test'))

    def test_plain_protocol_sends_no_system_prompt_and_reads_text(self):
        cfg = {'translation_provider': 'custom', 'translation_protocol': 'plain',
               'translation_base_url': 'http://127.0.0.1:18080/v1',
               'translation_model': 'Hy-MT3-1.8B-Q8_0.gguf', 'translation_api_key': ''}
        with patch('urllib.request.build_opener') as network:
            network.return_value.open.return_value.__enter__.return_value.read.return_value = json.dumps(
                {'choices': [{'message': {'content': '你好'}}]}).encode()
            self.assertEqual(translator.translate('Hello', cfg=cfg, strict=True), '你好')
            req = network.return_value.open.call_args.args[0]
            payload = json.loads(req.data)
        self.assertTrue(req.full_url.endswith('/chat/completions'))
        self.assertEqual(payload['max_tokens'], 4096)
        self.assertEqual([m['role'] for m in payload['messages']], ['user'])
        self.assertIn('Hello', payload['messages'][0]['content'])

    def test_plain_protocol_sends_bearer_token_to_remote(self):
        cfg = {'translation_provider': 'custom', 'translation_protocol': 'plain',
               'translation_base_url': 'https://example.test/v1',
               'translation_model': 'example-model', 'translation_api_key': 'test-only-token'}
        with patch('urllib.request.build_opener') as network:
            network.return_value.open.return_value.__enter__.return_value.read.return_value = json.dumps(
                {'choices': [{'message': {'content': '你好'}, 'finish_reason': 'stop'}]}).encode()
            self.assertEqual(translator.translate('Hello', cfg=cfg, strict=True), '你好')
            req = network.return_value.open.call_args.args[0]
        self.assertEqual(req.get_header('Authorization'), 'Bearer test-only-token')

    def test_plain_protocol_rejects_truncated_output(self):
        cfg = {'translation_provider': 'custom', 'translation_protocol': 'plain',
               'translation_base_url': 'http://127.0.0.1:18080/v1',
               'translation_model': 'Hy-MT3-1.8B-Q8_0.gguf', 'translation_api_key': ''}
        with patch.object(translator, '_post_json', return_value={
                'choices': [{'message': {'content': '半截'}, 'finish_reason': 'length'}]}):
            with self.assertRaisesRegex(ValueError, '^translation.truncated$'):
                translator._ai_batch(['Hello'], cfg, 5)
            with self.assertRaisesRegex(RuntimeError, '^translation.failed$'):
                translator.translate('Hello', cfg=cfg, strict=True)

    def test_plain_protocol_enforces_total_deadline(self):
        cfg = {'translation_provider': 'custom', 'translation_protocol': 'plain',
               'translation_base_url': 'http://127.0.0.1:18080/v1',
               'translation_model': 'Hy-MT3-1.8B-Q8_0.gguf', 'translation_api_key': ''}
        calls = []
        def fake_post(endpoint, payload, headers, timeout):
            calls.append(timeout)
            return {'choices': [{'message': {'content': '你好'}, 'finish_reason': 'stop'}]}
        with patch.object(translator, '_post_json', side_effect=fake_post), \
                patch.object(translator.time, 'monotonic', side_effect=[100.0, 100.0, 106.0]):
            with self.assertRaisesRegex(ValueError, '^translation.timeout$'):
                translator._ai_batch(['Hello', 'World'], cfg, 5)
        self.assertEqual(len(calls), 1)

    def test_ai_batch_splits_by_context_budget(self):
        texts = ['a' * 1200] * 4
        batches = list(translator._batch_segments(texts))
        self.assertEqual([len(batch) for batch in batches], [3, 1])
        self.assertTrue(all(sum(len(text) for text in batch) <= translator.MAX_BATCH_CHARS
                            for batch in batches))
        self.assertEqual(len(list(translator._batch_segments(['short'] * 40))), 1)

    def test_ai_batch_records_latency_without_text(self):
        import os
        import tempfile
        import ops_log
        with tempfile.TemporaryDirectory() as tmp:
            ops_log.set_path(os.path.join(tmp, "ops.jsonl"))
            ops_log.clear()
            try:
                with patch.object(translator, '_ai_batch', return_value=['你好']):
                    self.assertEqual(translator._timed_ai_batch(['秘密文本'], {'translation_provider': 'custom'}, 5), ['你好'])
                row = ops_log.recent(1)[0]
                self.assertEqual(row['kind'], 'ai')
                self.assertEqual(row['ok'], True)
                self.assertNotIn('秘密文本', json.dumps(row, ensure_ascii=False))
                with patch.object(translator, '_ai_batch', side_effect=RuntimeError('offline')):
                    with self.assertRaises(RuntimeError):
                        translator._timed_ai_batch(['x'], {'translation_provider': 'custom'}, 5)
                self.assertFalse(ops_log.recent(1)[0]['ok'])
            finally:
                ops_log.clear()
                ops_log.set_path(None)

    def test_fenced_code_is_untouched(self):
        source = 'Hello\n```python\nx = "Do not translate"\n```\n- World'
        with patch.object(translator, '_mymemory', side_effect=lambda text, timeout=10: '译' + text):
            self.assertEqual(translator.translate(source), '译Hello\n```python\nx = "Do not translate"\n```\n- 译World')

    def test_markdown_delimiters_and_link_destination_are_untouched(self):
        with patch.object(translator, '_mymemory', side_effect=lambda text, timeout=10: '译' + text):
            self.assertEqual(translator.translate('**Hello** [World](https://example.test/a?q=1)\n- *Item*'),
                             '**译Hello** [译World](https://example.test/a?q=1)\n- *译Item*')

    def test_html_preserves_tags_links_and_code(self):
        source='<h2>Title</h2><p>First <strong>bold</strong>.</p><ul><li>A</li><li>B</li></ul><a href="https://example.com/?a=1&amp;b=2">Link</a><pre>x=1</pre>'
        with patch.object(translator,'_mymemory',side_effect=lambda x, timeout=10:'译'+x):
            result=translator.translate(source)
        self.assertIn('<h2>译Title</h2>',result)
        self.assertIn('<li>译A</li><li>译B</li>',result)
        self.assertIn('href="https://example.com/?a=1&amp;b=2"',result)
        self.assertIn('<pre>x=1</pre>',result)
    def test_plain_lines_indent_and_bullets(self):
        with patch.object(translator,'_mymemory',side_effect=lambda x, timeout=10:'译'+x):
            self.assertEqual(translator.translate('# Title\n\n  - Item\nhttps://example.com'), '# 译Title\n\n  - 译Item\nhttps://example.com')
    def test_failure_preserves_original(self):
        with patch.object(translator,'_mymemory',side_effect=RuntimeError('secret')):
            self.assertEqual(translator.translate('<p>Hello</p>'),'<p>Hello</p>')
            with self.assertRaisesRegex(RuntimeError,'^translation.failed$'):
                translator.translate('Hello',strict=True)
    def test_ai_batch_and_html_escaping(self):
        cfg={'translation_provider':'deepseek','translation_api_key':'private'}
        with patch.object(translator,'_ai_batch',return_value=['<b>not markup</b>','二']) as call:
            out=translator.translate('<p>One</p><p>Two</p>',cfg=cfg)
        self.assertEqual(out,'<p>&lt;b&gt;not markup&lt;/b&gt;</p><p>二</p>')
        self.assertEqual(call.call_args.args[0],['One','Two'])
    def test_legacy_baidu_migration(self):
        self.assertEqual(translator.provider_config({},'id','key')[0],'baidu')
        self.assertEqual(translator.provider_config({})[0],'mymemory')
        self.assertEqual(translator.provider_config({'translation_provider':'mymemory'},'id','key')[0],'mymemory')
    def test_ai_rejects_insecure_remote_before_network(self):
        cfg={'translation_provider':'custom','translation_api_key':'secret','translation_model':'test','translation_base_url':'http://example.com/v1'}
        with patch('urllib.request.urlopen') as network:
            self.assertEqual(translator.translate('Hello',cfg=cfg),'Hello')
        network.assert_not_called()

    def test_loopback_allows_empty_key_and_omits_auth_header(self):
        replies = {
            'chat': ({'choices': [{'message': {'content': '["你好"]'}}]}, 'Authorization'),
            'responses': ({'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': '["你好"]'}]}]}, 'Authorization'),
            'anthropic': ({'content': [{'type': 'text', 'text': '["你好"]'}]}, 'x-api-key'),
            'gemini': ({'candidates': [{'content': {'parts': [{'text': '["你好"]'}]}}]}, 'x-goog-api-key'),
        }
        for protocol, (reply, auth_header) in replies.items():
            with self.subTest(protocol=protocol), patch('urllib.request.build_opener') as network:
                network.return_value.open.return_value.__enter__.return_value.read.return_value = json.dumps(reply).encode()
                cfg = {'translation_provider': 'custom', 'translation_protocol': protocol,
                       'translation_base_url': 'http://127.0.0.1:11434/v1',
                       'translation_model': 'example-model', 'translation_api_key': ''}
                self.assertEqual(translator.translate('Hello', cfg=cfg, strict=True), '你好')
                req = network.return_value.open.call_args.args[0]
                self.assertIsNone(req.get_header(auth_header), req.headers)

    def test_mymemory_chunks_share_total_deadline(self):
        clock = [100.0]
        calls = []
        def fake_mymemory(text, timeout=10):
            calls.append((len(text), timeout))
            clock[0] += 6
            return "译"
        with patch.object(translator, '_mymemory', side_effect=fake_mymemory), \
                patch.object(translator.time, 'monotonic', side_effect=lambda: clock[0]):
            with self.assertRaisesRegex(RuntimeError, '^translation.failed$'):
                translator.translate('a' * 1000, timeout=10, strict=True)
                self.assertEqual(len(calls), 2)
        self.assertEqual([length for length, _ in calls], [450, 450])
        self.assertEqual([timeout for _, timeout in calls], [10.0, 4.0])

    def test_baidu_chunks_share_total_deadline(self):
        clock = [200.0]
        calls = []
        def fake_baidu(text, appid, key, timeout=10):
            calls.append((len(text), timeout))
            clock[0] += 6
            return "译"
        with patch.object(translator, 'baidu_translate', side_effect=fake_baidu), \
                patch.object(translator.time, 'monotonic', side_effect=lambda: clock[0]):
            with self.assertRaisesRegex(RuntimeError, '^translation.failed$'):
                translator.translate('b' * 1000, appid='id', key='key', timeout=10, strict=True)
        self.assertEqual(len(calls), 2)
        self.assertEqual([length for length, _ in calls], [450, 450])
        self.assertEqual([timeout for _, timeout in calls], [10.0, 4.0])

    def test_remote_empty_key_is_rejected_before_network(self):
        cfg = {'translation_provider': 'custom', 'translation_protocol': 'chat',
               'translation_base_url': 'https://example.test/v1',
               'translation_model': 'example-model', 'translation_api_key': ''}
        with patch('urllib.request.build_opener') as network:
            self.assertEqual(translator.translate('Hello', cfg=cfg), 'Hello')
        network.assert_not_called()


if __name__=='__main__':unittest.main()
