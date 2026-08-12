#!/usr/bin/env python3
"""Bridge WebSocket fictif pour captures, documentation et découverte de l'UI.

Aucun micro, modèle, souvenir ou service externe n'est utilisé. Toutes les données
envoyées sont des exemples explicitement définis dans ce fichier.
"""

import asyncio
import json
import os

from websockets.asyncio.server import serve


HOST = os.getenv('MIRA_DEMO_HOST', '127.0.0.1')
PORT = int(os.getenv('MIRA_WS_PORT', '8765'))


async def send(websocket, event_type, **payload):
    await websocket.send(json.dumps({'type': event_type, **payload}, ensure_ascii=False))


async def play_use_case(websocket):
    await send(websocket, 'power', enabled=True)
    await send(websocket, 'camera', enabled=False)
    await send(websocket, 'screen_share', active=False)
    await send(websocket, 'state', state='idle')
    await send(websocket, 'scheduler', active=None, queue=[])
    await asyncio.sleep(1.5)

    await send(websocket, 'state', state='listening')
    await asyncio.sleep(1.1)
    question = 'Que reste-t-il à faire avant de publier Mira en open source ?'
    await send(websocket, 'transcript', text=question, confidence=0.97, speaker_id='demo')
    await asyncio.sleep(1.1)

    await send(websocket, 'state', state='thinking')
    await send(websocket, 'scheduler', active={
        'kind': 'user_task', 'text': question, 'state': 'thinking'
    }, queue=[])
    partials = [
        'Je vérifie la sécurité,',
        'Je vérifie la sécurité, les licences et la reproductibilité.',
    ]
    for text in partials:
        await send(websocket, 'partial', text=text)
        await asyncio.sleep(0.8)

    answer = (
        'La base est prête : secrets isolés, installation automatisée et contrôles '
        'de publication ajoutés. Il reste à renseigner l’URL finale du dépôt.'
    )
    await send(websocket, 'intent', text=answer, tools=[{
        'name': 'publication_check',
        'label': 'Audit de publication',
        'summary': 'Aucun secret ni souvenir réel utilisé dans cette démonstration.',
    }])
    await send(websocket, 'state', state='speaking')
    for level in (0.18, 0.42, 0.74, 0.35, 0.66, 0.22):
        await send(websocket, 'level', v=level)
        await asyncio.sleep(0.25)
    await send(websocket, 'scheduler', active=None, queue=[])
    await send(websocket, 'state', state='idle')


async def handle_message(websocket, raw):
    try:
        message = json.loads(raw)
    except json.JSONDecodeError:
        return
    kind = message.get('type')
    if kind == 'power':
        await send(websocket, 'power', enabled=bool(message.get('enabled')))
        await send(websocket, 'state', state='idle' if message.get('enabled') else 'stopped')
    elif kind == 'mute':
        await send(websocket, 'mute', muted=bool(message.get('muted')))
    elif kind == 'mute_output':
        await send(websocket, 'mute_output', muted=bool(message.get('muted')))
    elif kind == 'interrupt' and str(message.get('text', '')).strip():
        await send(websocket, 'user_text', text=str(message['text']).strip())
    elif kind == 'memory_browse':
        requested_kind = message.get('kind') or 'faits'
        if requested_kind == 'episode':
            items = [{
                'name': '2026-08-12-180000',
                'kind': 'episode',
                'text': (
                    '**camille** : Prépare le projet pour sa publication.\n\n'
                    '**robot** : Je commence par isoler les données privées.'
                ),
                'date': '2026-08-12',
            }]
        else:
            items = [
                {
                    'name': 'langue-preferee',
                    'kind': 'preference',
                    'text': 'L’utilisateur de démonstration préfère les réponses en français.',
                    'date': '2026-08-12',
                },
                {
                    'name': 'installation-simple',
                    'kind': 'fait',
                    'text': 'Mira propose une installation reproductible en une commande.',
                    'date': '2026-08-12',
                },
            ]
        await send(
            websocket, 'memory_browse_result', kind=requested_kind, items=items)


async def handler(websocket):
    scenario = asyncio.create_task(play_use_case(websocket))
    try:
        async for raw in websocket:
            await handle_message(websocket, raw)
    finally:
        scenario.cancel()


async def main():
    print(f'Démonstration fictive prête sur ws://{HOST}:{PORT}', flush=True)
    async with serve(handler, HOST, PORT, max_size=8 * 1024 * 1024):
        await asyncio.Future()


if __name__ == '__main__':
    asyncio.run(main())
