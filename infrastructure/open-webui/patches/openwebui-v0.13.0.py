#!/usr/bin/env python3
"""Fail-closed EAO overlay for the extracted Open WebUI v0.13.0 image layout."""
from pathlib import Path
import os
import re
import runpy

ROOT = Path(os.environ.get('EAO_PATCH_ROOT', '/app'))
BACKEND = ROOT / 'backend/open_webui'
BUILD = ROOT / 'build'
REVISION = 'eao-brand-v10'
IOS = '!((/iPhone|iPad|iPod/i).test(navigator.userAgent)||(navigator.platform==="MacIntel"&&navigator.maxTouchPoints>1))'


def replace_once(path: Path, old: str, new: str) -> None:
    source = path.read_text(encoding='utf-8')
    if source.count(old) != 1 or old == new:
        raise ValueError(f'{path}: expected one anchor, found {source.count(old)}: {old[:90]!r}')
    path.write_text(source.replace(old, new, 1), encoding='utf-8')


def bundle_with(*needles: str) -> Path:
    matches = []
    for path in (BUILD / '_app/immutable').rglob('*.js'):
        source = path.read_text(encoding='utf-8', errors='ignore')
        if all(needle in source for needle in needles):
            matches.append(path)
    if len(matches) != 1:
        raise ValueError(f'expected one bundle containing {needles}, found {len(matches)}')
    return matches[0]


def brand() -> None:
    env = BACKEND / 'env.py'
    replace_once(env, "if WEBUI_NAME != 'Open WebUI':\n    WEBUI_NAME += ' (Open WebUI)'\n", '')
    main = BACKEND / 'main.py'
    source = main.read_text()
    start = source.index("            'icons': [")
    end = source.index("            'share_target': {", start)
    if source[start:end].count("'src': '/static/logo.png'") != 2:
        raise ValueError('manifest icon shape changed')
    icons = "            'icons': [\n" + ''.join(
        "                {'src': '/static/web-app-manifest-%s.png?v=%s', 'type': 'image/png', 'sizes': '%sx%s', 'purpose': '%s'},\n"
        % (size + 'x' + size + ('-maskable' if purpose == 'maskable' else ''), REVISION, size, size, purpose)
        for purpose in ('any', 'maskable') for size in ('192', '512')
    ) + "            ],\n"
    main.write_text(source[:start] + icons + source[end:])
    replace_once(main, "            'name': app.state.WEBUI_NAME,\n            'short_name': app.state.WEBUI_NAME,", "            'name': 'EAO',\n            'short_name': 'EAO',")
    index = BUILD / 'index.html'
    replace_once(index, '<title>Open WebUI</title>', '<title>Enterprise AI Office</title>')
    html = index.read_text()
    for asset in ('favicon.png', 'favicon-96x96.png', 'favicon.svg', 'favicon.ico', 'apple-touch-icon.png', 'splash.png', 'splash-dark.png'):
        old = '/static/' + asset
        if old not in html:
            raise ValueError(f'missing branding asset {old}')
        html = html.replace(old, old + '?v=' + REVISION)
    if html.count('href="/manifest.json"') != 1:
        raise ValueError('manifest link changed')
    html = html.replace('href="/manifest.json"', 'href="/manifest.json?v=' + REVISION + '"')
    anchor = '<link rel="manifest" href="/manifest.json?v=' + REVISION + '" crossorigin="use-credentials" />'
    html = html.replace(anchor, anchor + '\n\t\t<meta name="apple-mobile-web-app-title" content="EAO" />')
    index.write_text(html)
    (BUILD / 'eao-brand-revision.txt').write_text(REVISION + '\n')
    startup = bundle_with('="Open WebUI",', '="",')
    source = startup.read_text()
    matches = list(re.finditer(r'([A-Za-z_$][\w$]*)="Open WebUI",([A-Za-z_$][\w$]*)=""', source))
    if len(matches) != 1:
        raise ValueError('startup APP_NAME shape changed')
    match = matches[0]
    startup.write_text(source[:match.start()] + f'{match[1]}="Enterprise AI Office",{match[2]}=""' + source[match.end():])


def backend() -> None:
    main = BACKEND / 'main.py'
    replace_once(main, "                            'user': user,\n                            'metadata': title_metadata,", "                            'user': user,\n                            'model': model,\n                            'metadata': title_metadata,")
    middleware = BACKEND / 'utils/middleware.py'
    # Stopped replies skip normal chat:completion/outlet cleanup.
    # Settle persisted status rows while preserving upstream partial output.
    replace_once(middleware,
        """                    if save_to_chat:
                        await Chats.upsert_message_to_chat_by_id_and_message_id(
                            metadata['chat_id'],
                            metadata['message_id'],
                            {
                                'done': True,
                                'output': cancelled_output,
                            },
                        )""",
        """                    if save_to_chat:
                        cancelled_statuses = None
                        try:
                            existing = await Chats.get_message_by_id_and_message_id(
                                metadata['chat_id'], metadata['message_id']
                            )
                            prior_statuses = existing.get('statusHistory') if isinstance(existing, dict) else None
                            if isinstance(prior_statuses, list):
                                cancelled_statuses = []
                                for item in prior_statuses:
                                    if isinstance(item, dict):
                                        item = {**item, 'done': True}
                                        if item.get('description') == 'Assistant is working…':
                                            item['hidden'] = True
                                    cancelled_statuses.append(item)
                        except Exception:
                            log.warning('EAO cancelled status cleanup unavailable', exc_info=True)
                        await Chats.upsert_message_to_chat_by_id_and_message_id(
                            metadata['chat_id'],
                            metadata['message_id'],
                            {
                                'done': True,
                                'output': cancelled_output,
                                **({'statusHistory': cancelled_statuses} if cancelled_statuses is not None else {}),
                            },
                        )""")
    replace_once(middleware,
        "                        message_content = message.get('content') or get_output_text(message.get('output'))",
        """                        # EAO delivery markers are transport data, not visible originalContent.
                        if isinstance(original_content, str):
                            original_content = re.sub(
                                r'<!--EAO_FILE_DELIVERY:nas:v1:[A-Za-z0-9_-]+-->',
                                '', original_content,
                            )
                            original_content = re.sub(r'\\n{3,}', '\\n\\n', original_content).strip()
                        message_content = message.get('content') or get_output_text(message.get('output'))""")
    audio = BACKEND / 'routers/audio/__init__.py'
    # Ollama's OpenAI-compatible ASR endpoint honors a transcription 'prompt'
    # as context; keep this scoped to Qwen3-ASR and preserve language detection.
    replace_once(audio,
        "            payload = {'model': await Config.get('audio.stt.model')}\n            if language:\n",
        """            payload = {'model': await Config.get('audio.stt.model')}
            if 'qwen3-asr' in str(payload['model'] or '').lower():
                payload['prompt'] = (
                    'For Chinese speech, transcribe in Simplified Chinese (zh-CN), '
                    'never Traditional Chinese. Transcribe exactly as spoken; '
                    'preserve English names, product identifiers and numbers; do not translate.'
                )
            if language:
""")
    replace_once(audio,
        "        data = await r.json()\n\n        async with aiofiles.open(os.path.join(file_dir, f'{id}.json'), 'w') as f:",
        """        stt_model = (await Config.get('audio.stt.model') or '').lower()
        data = await r.json(content_type=None) if 'qwen3-asr' in stt_model else await r.json()
        text = data.get('text') if isinstance(data, dict) else None
        if ('qwen3-asr' in stt_model and isinstance(text, str)
                and text.lstrip().startswith('language ') and '<asr_text>' in text):
            data['text'] = text.split('<asr_text>', 1)[1].strip()

        async with aiofiles.open(os.path.join(file_dir, f'{id}.json'), 'w') as f:""")
    images = BACKEND / 'routers/images.py'
    for name, anchor in (
        ('IMAGES_OPENAI_API_BASE_URL', "            url = f'{image_config.IMAGES_OPENAI_API_BASE_URL}/images/generations'"),
        ('IMAGES_EDIT_OPENAI_API_BASE_URL', "            headers = {\n                'Authorization': f'Bearer {image_config.IMAGES_EDIT_OPENAI_API_KEY}',\n            }\n\n            if ENABLE_FORWARD_USER_INFO_HEADERS:\n                headers = include_user_info_headers(headers, user)\n\n            data = {\n                'model': model,"),
    ):
        guard = f"""            # EAO Docker-to-host loopback image gateway compatibility.
            _eao_image_api = urlparse(image_config.{name})
            if _eao_image_api.hostname == 'host.docker.internal':
                headers['Host'] = f'localhost:{{_eao_image_api.port}}' if _eao_image_api.port else 'localhost'

"""
        if name == 'IMAGES_EDIT_OPENAI_API_BASE_URL':
            replace_once(images, anchor, anchor.replace(
                "            data = {\n                'model': model,",
                guard + "            data = {\n                'model': model,",
            ))
        else:
            replace_once(images, anchor, guard + anchor)


def frontend() -> None:
    index = BUILD / 'index.html'
    # Native v0.13.0 config.default_locale selects zh-CN for first-time visitors.
    # Respect browser-saved locale; do not seed localStorage before the app boots.
    service = runpy.run_path(str(Path(__file__).with_name('openwebui-v0.13.0-service-unavailable.py')))['SCRIPT']
    replace_once(index, '\t\t<title>Enterprise AI Office</title>', service + '\t\t<title>Enterprise AI Office</title>')

    chat = bundle_with('followUps', 'statusHistory', 'chat:completion')
    # v0.13.0 exposes the first follow-up through a reactive state accessor.
    replace_once(
        chat,
        'get followUpSuggestion(){return e(St)}',
        'get followUpSuggestion(){return ((o()?.insertFollowUpPrompt)??!1)&&' + IOS + '?e(St):""}',
    )
    # Cancel must close persisted status rows even if no completion event follows.
    replace_once(
        chat,
        'Ce==="chat:tasks:cancel"&&(K(),Y.output&&(pe.output=Y.output),pe.done=!0,a(me,!1))',
        'Ce==="chat:tasks:cancel"&&(Array.isArray(pe.statusHistory)&&(pe.statusHistory=pe.statusHistory.map(s=>({...s,done:!0,hidden:s.description==="Assistant is working… "?!0:s.hidden}))),K(),Y.output&&(pe.output=Y.output),pe.done=!0,a(me,!1))'.replace('… ', '…'),
    )

    editor = bundle_with('followUpSuggestion', 'generateCompletion:async')
    replace_once(
        editor,
        '...Nt()||Pt()?[e4.configure({generateCompletion:async E=>{',
        '...' + IOS + '&&(Nt()||Pt())?[e4.configure({generateCompletion:async E=>{',
    )

    modal = bundle_with('id:"file-preview"', 'No content')
    fallback = 'const ge=ye(()=>(D(u()),S(()=>(u()?.file?.data?.content??"").trim()||"No content")))'
    replacement = fallback.replace(
        '"No content"',
        '(u()?.file?.meta?.data?.eao_delivery===!0?"此文件为 EAO 交付附件，未建立文本索引。请使用“预览”查看原文件或下载。":"No content")',
    )
    replace_once(modal, fallback, replacement)

    # v0.13.0 moved the preview DOM. Place the NAS download link directly below it.
    header = 'nd(Ot,{get content(){return i(Et)},id:"file-preview"})}C(_t);'
    download = """nd(Ot,{get content(){return i(Et)},id:"file-preview"})}var eaoDl=document.createElement("a");eaoDl.textContent="下载";eaoDl.setAttribute("aria-label","下载");eaoDl.style.cssText="display:none;margin-top:.75rem;text-decoration:underline;cursor:pointer";Ot.after(eaoDl);H(()=>{var item=u(),meta=item?.file?.meta?.data;if(meta?.eao_delivery===!0){var id=item.id??item.tempId,name=item.name??"file";eaoDl.href=en+"/files/"+id+"/content/"+encodeURIComponent(name);eaoDl.setAttribute("download",name);eaoDl.style.display="inline-flex"}else eaoDl.style.display="none"});C(_t);"""
    replace_once(modal, header, download)


def main() -> None:
    brand()
    backend()
    frontend()
    print('Installed EAO Open WebUI v0.13.0 overlay')


if __name__ == '__main__':
    main()
