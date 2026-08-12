#!/usr/bin/env python3
"""Mesure locale des performances de Pocket TTS/Estelle dans MIRA."""

import json
import os
import time
import wave
from pathlib import Path

import numpy as np
import torch
from pocket_tts import TTSModel


TEXTS = [
    "Bonjour Camille. Je suis MIRA, prête à vous aider. Que puis-je faire pour vous ?",
    (
        "La réunion commence mardi 18 août à 14 heures 30. "
        "Je peux aussi lire un message, expliquer une erreur ou résumer votre écran."
    ),
]
ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / 'bench' / 'tts_samples' / 'pocket-estelle'


def write_wav(path, audio, sample_rate):
    pcm = (np.clip(audio, -1.0, 1.0) * 32767.0).astype('<i2')
    with wave.open(str(path), 'wb') as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        output.writeframes(pcm.tobytes())


def main():
    language = os.environ.get('MIRA_POCKET_LANGUAGE', 'french_24l')
    voice = os.environ.get('MIRA_POCKET_VOICE', 'estelle')
    threads = max(1, int(os.environ.get('MIRA_POCKET_THREADS', '2')))
    temperature = float(os.environ.get('MIRA_POCKET_TEMPERATURE', '0.7'))
    torch.set_num_threads(threads)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    started = time.perf_counter()
    model = TTSModel.load_model(
        language=language,
        temp=temperature,
        quantize=False,
    )
    state = model.get_state_for_audio_prompt(voice)
    load_seconds = time.perf_counter() - started
    results = []

    for index, text in enumerate(TEXTS, start=1):
        started = time.perf_counter()
        audio = (
            model.generate_audio(state, text).detach().float().cpu()
            .numpy().reshape(-1).astype('float32')
        )
        synthesis_seconds = time.perf_counter() - started
        duration_seconds = len(audio) / model.sample_rate
        output_path = OUTPUT_DIR / f'mira-fr-{index}.wav'
        write_wav(output_path, audio, model.sample_rate)
        result = {
            'text': text,
            'file': str(output_path),
            'sample_rate': model.sample_rate,
            'audio_seconds': round(duration_seconds, 3),
            'synthesis_seconds': round(synthesis_seconds, 3),
            'real_time_factor': round(
                synthesis_seconds / max(duration_seconds, 0.001), 3),
            'peak': round(float(np.max(np.abs(audio))), 4),
            'rms': round(float(np.sqrt(np.mean(np.square(audio)))), 4),
        }
        results.append(result)
        print(
            f"[{index}] {duration_seconds:.2f}s audio en "
            f"{synthesis_seconds:.2f}s (RTF={result['real_time_factor']:.3f}) "
            f"-> {output_path}",
            flush=True,
        )

    report = {
        'engine': f'pocket-tts-{language}-{voice}',
        'load_seconds': round(load_seconds, 3),
        'samples': results,
    }
    report_path = OUTPUT_DIR / 'benchmark.json'
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + '\n',
        encoding='utf-8',
    )
    print(f'Chargement : {load_seconds:.2f}s. Rapport : {report_path}')


if __name__ == '__main__':
    main()
