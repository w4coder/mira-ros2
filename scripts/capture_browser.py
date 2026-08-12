#!/usr/bin/env python3
"""Capture la démo avec Chrome/CDP lorsque agent-browser n'est pas disponible."""

import base64
import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

from websockets.sync.client import connect


ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / 'docs' / 'assets'
URL = os.getenv('MIRA_CAPTURE_URL', 'http://127.0.0.1:3000/')
DEBUG_PORT = int(os.getenv('MIRA_CHROME_DEBUG_PORT', '9223'))
FPS = 12
DURATION = 15.0


def wait_for_page():
    endpoint = f'http://127.0.0.1:{DEBUG_PORT}/json'
    for _ in range(80):
        try:
            pages = json.load(urllib.request.urlopen(endpoint, timeout=0.5))
            page = next(item for item in pages if item.get('type') == 'page')
            return page['webSocketDebuggerUrl']
        except Exception:
            time.sleep(0.1)
    raise RuntimeError('Chrome CDP ne répond pas.')


def main():
    chrome = shutil.which('google-chrome') or shutil.which('chromium')
    ffmpeg = shutil.which('ffmpeg')
    if not chrome or not ffmpeg:
        raise RuntimeError('Google Chrome/Chromium et ffmpeg sont nécessaires.')

    ASSETS.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='mira-capture-') as temp:
        temp_path = Path(temp)
        frame_dir = temp_path / 'frames'
        frame_dir.mkdir()
        process = subprocess.Popen([
            chrome,
            '--headless=new',
            '--no-sandbox',
            '--disable-dev-shm-usage',
            '--hide-scrollbars',
            '--window-size=1440,900',
            '--remote-allow-origins=*',
            f'--remote-debugging-port={DEBUG_PORT}',
            f'--user-data-dir={temp_path / "chrome"}',
            'about:blank',
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            websocket_url = wait_for_page()
            with connect(websocket_url, origin='http://127.0.0.1') as ws:
                command_id = 0

                def command(method, params=None):
                    nonlocal command_id
                    command_id += 1
                    current = command_id
                    ws.send(json.dumps({
                        'id': current, 'method': method, 'params': params or {},
                    }))
                    while True:
                        message = json.loads(ws.recv(timeout=5))
                        if message.get('id') == current:
                            if 'error' in message:
                                raise RuntimeError(message['error'])
                            return message.get('result', {})

                command('Page.enable')
                command('Emulation.setDeviceMetricsOverride', {
                    'width': 1440, 'height': 900, 'deviceScaleFactor': 1, 'mobile': False,
                })
                command('Page.navigate', {'url': URL})
                time.sleep(0.8)
                command('Page.startScreencast', {
                    'format': 'png', 'maxWidth': 1440, 'maxHeight': 900, 'everyNthFrame': 1,
                })

                started = time.monotonic()
                next_frame = 0.0
                frame_number = 0
                captures = {
                    2.3: ASSETS / 'mira-listening.png',
                    4.9: ASSETS / 'mira-speaking.png',
                    8.5: ASSETS / 'mira-conversation.png',
                }
                completed = set()

                while time.monotonic() - started < DURATION:
                    message = json.loads(ws.recv(timeout=2))
                    if message.get('method') != 'Page.screencastFrame':
                        continue
                    params = message['params']
                    ws.send(json.dumps({
                        'id': command_id + 1,
                        'method': 'Page.screencastFrameAck',
                        'params': {'sessionId': params['sessionId']},
                    }))
                    command_id += 1
                    elapsed = time.monotonic() - started
                    image = base64.b64decode(params['data'])
                    if elapsed >= next_frame:
                        (frame_dir / f'{frame_number:05d}.png').write_bytes(image)
                        frame_number += 1
                        next_frame += 1 / FPS
                    for target, destination in captures.items():
                        if elapsed >= target and target not in completed:
                            destination.write_bytes(image)
                            completed.add(target)

                command('Page.stopScreencast')
                command('Runtime.evaluate', {
                    'expression': "Array.from(document.querySelectorAll('button')).find((button) => button.textContent.includes('Mémoire'))?.click()",
                })
                time.sleep(0.6)
                memory_capture = command('Page.captureScreenshot', {'format': 'png'})
                (ASSETS / 'mira-memory.png').write_bytes(
                    base64.b64decode(memory_capture['data']))
        finally:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()

        output_mp4 = ASSETS / 'mira-use-case.mp4'
        subprocess.run([
            ffmpeg, '-y', '-loglevel', 'error', '-framerate', str(FPS),
            '-i', str(frame_dir / '%05d.png'), '-c:v', 'libx264',
            '-preset', 'medium', '-crf', '23', '-pix_fmt', 'yuv420p',
            '-movflags', '+faststart', str(output_mp4),
        ], check=True)
        subprocess.run([
            ffmpeg, '-y', '-loglevel', 'error', '-i', str(output_mp4),
            '-vf', (
                'fps=10,scale=900:-1:flags=lanczos,split[s0][s1];'
                '[s0]palettegen=max_colors=128[p];'
                '[s1][p]paletteuse=dither=bayer:bayer_scale=4'
            ),
            '-loop', '0', str(ASSETS / 'mira-use-case-preview.gif'),
        ], check=True)

    print(f'Médias créés dans {ASSETS}')


if __name__ == '__main__':
    main()
