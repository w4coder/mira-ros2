#!/usr/bin/env python3
"""Mesure locale des performances de la voix française Piper de MIRA."""

import json
import os
import time
import wave
from pathlib import Path

import numpy as np
from piper import PiperVoice
from piper.config import SynthesisConfig


TEXTS = [
    "Bonjour Camille. Je suis MIRA, prête à vous aider. Que puis-je faire pour vous ?",
    (
        "La réunion commence mardi 18 août à 14 heures 30. "
        "Je peux aussi lire un message, expliquer une erreur ou résumer votre écran."
    ),
]
ROOT = Path(__file__).resolve().parents[1]
MODEL = Path(os.environ.get(
    'MIRA_VOICE_MODEL',
    Path(os.environ.get('MIRA_DATA_DIR', '~/.local/share/mira')).expanduser()
    / 'models' / 'fr_FR-upmc-medium.onnx',
))
OUTPUT_DIR = ROOT / 'bench' / 'tts_samples' / 'piper-upmc'


def write_wav(path, audio, sample_rate):
    pcm = np.clip(audio, -1.0, 1.0)
    pcm = (pcm * 32767.0).astype('<i2')
    with wave.open(str(path), 'wb') as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        output.writeframes(pcm.tobytes())


def main():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    voice = PiperVoice.load(MODEL)
    load_seconds = time.perf_counter() - started
    config = SynthesisConfig(speaker_id=1)
    results = []

    for index, text in enumerate(TEXTS, start=1):
        started = time.perf_counter()
        chunks = list(voice.synthesize(text, syn_config=config))
        synthesis_seconds = time.perf_counter() - started
        audio = np.concatenate([chunk.audio_float_array for chunk in chunks]).astype('float32')
        duration_seconds = len(audio) / voice.config.sample_rate
        output_path = OUTPUT_DIR / f'mira-fr-{index}.wav'
        write_wav(output_path, audio, voice.config.sample_rate)
        result = {
            'text': text,
            'file': str(output_path),
            'sample_rate': voice.config.sample_rate,
            'audio_seconds': round(duration_seconds, 3),
            'synthesis_seconds': round(synthesis_seconds, 3),
            'real_time_factor': round(synthesis_seconds / max(duration_seconds, 0.001), 3),
            'peak': round(float(np.max(np.abs(audio))), 4),
            'rms': round(float(np.sqrt(np.mean(np.square(audio)))), 4),
        }
        results.append(result)
        print(
            f"[{index}] {duration_seconds:.2f}s audio en {synthesis_seconds:.2f}s "
            f"(RTF={result['real_time_factor']:.3f}) -> {output_path}",
            flush=True,
        )

    report = {
        'engine': 'piper-fr_FR-upmc-medium-speaker-1',
        'load_seconds': round(load_seconds, 3),
        'samples': results,
    }
    report_path = OUTPUT_DIR / 'benchmark.json'
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(f'Chargement : {load_seconds:.2f}s. Rapport : {report_path}')


if __name__ == '__main__':
    main()
