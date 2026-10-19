"""Offline regression against the extracted official v0.12.3 image contents."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
import glob
import yaml

HERE = Path(__file__).parent
PATCH = HERE / 'patches/openwebui-v0.12.3.py'
GATE = HERE / 'patches/install-eao-frontend-version-gate-v0.12.3.py'
UPSTREAM = Path(os.environ.get('EAO_OWUI_V0123_UPSTREAM', '/tmp/eao-owui-v0123-upstream'))


class V0123CompatibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.extracted_available = (UPSTREAM / 'open_webui/main.py').is_file() and (UPSTREAM / 'immutable').is_dir()
        if not cls.extracted_available:
            # Upgrade Manager also runs these tests inside the built candidate,
            # where /app is present but the supervisor's extracted source is not.
            cls.tmp = None
            cls.root = Path('/app')
            cls.build = cls.root / 'build'
            cls.backend = cls.root / 'backend/open_webui'
            if not (cls.build / 'index.html').is_file() or not (cls.backend / 'main.py').is_file():
                raise AssertionError(f'v0.12.3 extracted source or built candidate required: {UPSTREAM}')
            return
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        backend = cls.root / 'backend'
        build = cls.root / 'build'
        (build / '_app').mkdir(parents=True)
        shutil.copytree(UPSTREAM / 'open_webui', backend / 'open_webui')
        shutil.copytree(UPSTREAM / 'immutable', build / '_app/immutable')
        shutil.copy2(UPSTREAM / 'index.html', build / 'index.html')
        result = subprocess.run(['python3', str(PATCH)], env={**os.environ, 'EAO_PATCH_ROOT': str(cls.root)},
                                capture_output=True, text=True)
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)
        spec = importlib.util.spec_from_file_location('eao_gate_v0123', GATE)
        gate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gate)
        gate.BUILD_DIR = build
        gate.MAIN_PY = backend / 'open_webui/main.py'
        gate.INDEX_HTML = build / 'index.html'
        gate.VERSION_JSON = build / 'eao-frontend-version.json'
        gate.CUSTOM_CSS_SOURCE = HERE / 'branding/custom.css'
        gate.main()
        cls.build = build
        cls.backend = backend / 'open_webui'

    @classmethod
    def tearDownClass(cls):
        if cls.tmp is not None:
            cls.tmp.cleanup()

    def bundle(self, marker):
        matches = [p.read_text(errors='ignore') for p in (self.build / '_app/immutable').rglob('*.js')
                   if marker in p.read_text(errors='ignore')]
        self.assertEqual(len(matches), 1, marker)
        return matches[0]

    def test_brand_and_cache_revision(self):
        page = (self.build / 'index.html').read_text()
        main = (self.backend / 'main.py').read_text()
        self.assertIn('<title>Enterprise AI Office</title>', page)
        self.assertIn('apple-mobile-web-app-title" content="EAO"', page)
        self.assertIn('href="/manifest.json?v=eao-brand-v9"', page)
        self.assertIn('href="/static/custom.css?v=eao-', page)
        self.assertIn('eao-frontend-update-notice', page)
        self.assertEqual(main.count("'purpose': 'maskable'"), 2)
        self.assertIn('/static/web-app-manifest-512x512-maskable.png?v=eao-brand-v9', main)
        self.assertIn("'Cache-Control': 'no-store, max-age=0'", main)
        self.assertNotIn("WEBUI_NAME += ' (Open WebUI)'", (self.backend / 'env.py').read_text())

    def test_locale_and_chat_outage_guard(self):
        page = (self.build / 'index.html').read_text()
        self.assertNotIn('eao-default-locale', page)
        self.assertNotIn("localStorage.setItem('locale','zh-CN')", page)
        # Official startup reads config.default_locale and does not overwrite
        # the user's explicit language preference (localStorage.locale).
        upstream_startup = self.bundle('!localStorage.locale')
        self.assertIn('O.default_locale?O.default_locale:', upstream_startup)
        self.assertIn('if(await On(O==null?void 0:O.default_locale', upstream_startup)
        self.assertIn('await Ln(Me)', upstream_startup)
        self.assertIn("'default_locale': str(DEFAULT_LOCALE)", (self.backend / 'main.py').read_text())
        self.assertIn('EAO_SERVICE_UNAVAILABLE_FETCH_GUARD', page)
        self.assertIn("error?.name !== 'AbortError'", page)
        self.assertIn("url.origin === window.location.origin", page)
        self.assertIn("/api/chat/completions", page)

    def test_delivery_redaction_and_modal_download(self):
        middleware = (self.backend / 'utils/middleware.py').read_text()
        self.assertIn('EAO_FILE_DELIVERY:nas:v1:', middleware)
        self.assertEqual(re.sub(r'<!--EAO_FILE_DELIVERY:nas:v1:[A-Za-z0-9_-]+-->', '',
                                'Ready <!--EAO_FILE_DELIVERY:nas:v1:abc_123-->').strip(), 'Ready')
        modal = self.bundle('eaoDownload.textContent="下载"')
        self.assertIn('meta?.eao_delivery===!0', modal)
        self.assertIn('/content/${encodeURIComponent(name)}', modal)
        self.assertIn('eaoDownload.style.display="none"', modal)
        self.assertIn('未建立文本索引', modal)
        self.assertIn('"No content"', modal)

    def test_audio_images_and_title(self):
        audio = (self.backend / 'routers/audio/__init__.py').read_text()
        self.assertIn("r.json(content_type=None) if 'qwen3-asr'", audio)
        self.assertIn("data['text'] = text.split('<asr_text>', 1)[1].strip()", audio)
        # Qwen3-ASR requests Simplified Chinese without changing other STT providers.
        self.assertIn("if 'qwen3-asr' in str(payload['model'] or '').lower():", audio)
        self.assertIn("payload['prompt'] = (", audio)
        self.assertIn('Simplified Chinese (zh-CN)', audio)
        self.assertIn('preserve English names, product identifiers and numbers', audio)
        self.assertIn("'model': model,\n                            'metadata': title_metadata,", (self.backend / 'main.py').read_text())
        images = (self.backend / 'routers/images.py').read_text()
        self.assertEqual(images.count("headers['Host'] = f'localhost:"), 2)
        self.assertEqual(images.count("hostname == 'host.docker.internal'"), 2)

    def test_followup_ios_and_completion(self):
        chat = self.bundle('get followUpSuggestion(){return ((o()?.insertFollowUpPrompt)')
        self.assertIn('navigator.maxTouchPoints>1', chat)
        self.assertIn('?r(br):""}', chat)
        self.assertIn('yt.statusHistory=yt.statusHistory.map', chat)
        self.assertIn('hidden:s.description==="Assistant is working…"', chat)
        editor = self.bundle('generateCompletion:async k=>')
        self.assertIn('Vb(b().view,!((/iPhone|iPad|iPod/i)', editor)
        self.assertIn('&&(ke()||xe())?[Wb.configure', editor)

    def test_cancel_closes_visible_and_persisted_status(self):
        # The native v0.12.3 cancellation flow closes output items, but
        # does not settle EAO's independently emitted status history.
        chat = self.bundle('chat:tasks:cancel')
        self.assertIn('else if(Vt==="chat:tasks:cancel"){Array.isArray(yt.statusHistory)', chat)
        self.assertIn('yt.statusHistory=yt.statusHistory.map(s=>({...s,done:!0', chat)
        middleware = (self.backend / 'utils/middleware.py').read_text()
        self.assertIn("prior_statuses = existing.get('statusHistory')", middleware)
        self.assertIn("item = {**item, 'done': True}", middleware)
        self.assertIn("if item.get('description') == 'Assistant is working…':", middleware)
        self.assertIn("item['hidden'] = True", middleware)
        self.assertIn("'statusHistory': cancelled_statuses", middleware)
        self.assertIn("'output': cancelled_output", middleware)
        self.assertIn("await clear_response_stream(request.app.state.redis, response_stream_task_id)", middleware)

    def test_fails_closed_on_reapplication(self):
        if not self.extracted_available:
            self.skipTest('candidate image contains the already applied overlay')
        result = subprocess.run(['python3', str(PATCH)], env={**os.environ, 'EAO_PATCH_ROOT': str(self.root)},
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('expected one anchor', result.stderr)

    def test_patch_primitives_reject_missing_and_duplicate_anchors(self):
        spec = importlib.util.spec_from_file_location('eao_overlay_v0123', PATCH)
        overlay = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(overlay)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'anchor.py'
            for source in ('removed', 'anchor anchor'):
                with self.subTest(source=source):
                    path.write_text(source)
                    with self.assertRaisesRegex(ValueError, 'expected one anchor'):
                        overlay.replace_once(path, 'anchor', 'replacement')
                    self.assertEqual(path.read_text(), source)
            overlay.BUILD = Path(tmp)
            chunks = Path(tmp) / '_app/immutable'
            chunks.mkdir(parents=True)
            with self.assertRaisesRegex(ValueError, 'found 0'):
                overlay.bundle_with('target')
            (chunks / 'one.js').write_text('target')
            (chunks / 'two.js').write_text('target')
            with self.assertRaisesRegex(ValueError, 'found 2'):
                overlay.bundle_with('target')

    def test_cancel_cleanup_behavior_preserves_partial_output_and_status_details(self):
        import ast
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, Mock
        source = (self.backend / 'utils/middleware.py').read_text()
        tree = ast.parse(source)
        blocks = [node for node in ast.walk(tree) if isinstance(node, ast.If)
                  and ast.unparse(node.test) == 'save_to_chat'
                  and any(isinstance(child, ast.Name) and child.id == 'cancelled_statuses'
                          for child in ast.walk(node))]
        self.assertEqual(len(blocks), 1)
        # Execute the actual patched cancellation persistence block, with only
        # its external Chat store replaced. A substring check cannot prove this.
        function = ast.AsyncFunctionDef(
            name='cleanup', args=ast.arguments(posonlyargs=[], args=[], kwonlyargs=[],
                                             kw_defaults=[], defaults=[]),
            body=blocks[0].body, decorator_list=[])
        code = ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[]))
        statuses = [{'description': 'Assistant is working…', 'done': False},
                    {'description': 'Read source', 'done': False, 'detail': 'retained'},
                    {'description': 'Already done', 'done': True, 'hidden': True}, 'legacy']
        partial = [{'type': 'message', 'content': [{'type': 'output_text', 'text': 'partial'}]}]
        chats = SimpleNamespace(get_message_by_id_and_message_id=AsyncMock(),
                                upsert_message_to_chat_by_id_and_message_id=AsyncMock())
        scope = {'Chats': chats, 'metadata': {'chat_id': 'synthetic-chat', 'message_id': 'reply'},
                 'cancelled_output': partial, 'log': Mock()}
        exec(compile(code, '<candidate-cancel-cleanup>', 'exec'), scope)
        for existing in ({'statusHistory': statuses}, {}, None):
            with self.subTest(existing=existing):
                chats.get_message_by_id_and_message_id.return_value = existing
                asyncio.run(scope['cleanup']())
                saved = chats.upsert_message_to_chat_by_id_and_message_id.call_args.args[2]
                self.assertIs(saved['output'], partial)
                self.assertTrue(saved['done'])
                if existing and 'statusHistory' in existing:
                    self.assertEqual(saved['statusHistory'], [
                        {'description': 'Assistant is working…', 'done': True, 'hidden': True},
                        {'description': 'Read source', 'done': True, 'detail': 'retained'},
                        {'description': 'Already done', 'done': True, 'hidden': True}, 'legacy'])
                    self.assertFalse(statuses[0]['done'])
                else:
                    self.assertNotIn('statusHistory', saved)
        chats.get_message_by_id_and_message_id.side_effect = RuntimeError('store unavailable')
        asyncio.run(scope['cleanup']())
        saved = chats.upsert_message_to_chat_by_id_and_message_id.call_args.args[2]
        self.assertIs(saved['output'], partial)
        self.assertTrue(saved['done'])
        self.assertNotIn('statusHistory', saved)
        scope['log'].warning.assert_called_once()

    def test_registered_image_assertions(self):
        entry = yaml.safe_load((HERE / 'compatibility.yaml').read_text())['versions']['v0.12.3']
        for assertion in entry['image_assertions']:
            locator = assertion.get('path') or assertion.get('glob')
            locator = locator.replace('/app/', str(self.root) + '/')
            files = [Path(locator)] if assertion.get('path') else [Path(p) for p in glob.glob(locator, recursive=True)]
            self.assertTrue(any(p.is_file() and all(m in p.read_text(errors='ignore') for m in assertion['contains'])
                                for p in files), assertion['id'])


if __name__ == '__main__':
    unittest.main()
