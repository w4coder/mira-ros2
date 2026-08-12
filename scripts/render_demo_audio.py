#!/usr/bin/env python3
"""Génère hors ligne la réponse vocale utilisée dans la vidéo de démonstration."""

import argparse
import os
import wave
from pathlib import Path

import numpy as np
import torch
from pocket_tts import TTSModel

from demo_scenario import DEMO_ANSWER


def write_wav(path, audio, sample_rate):
    pcm = (np.clip(audio, -1.0, 1.0) * 32767.0).astype('<i2')
    with wave.open(str(path), 'wb') as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        output.writeframes(pcm.tobytes())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    args = parser.parse_args()

    language = os.environ.get('MIRA_POCKET_LANGUAGE', 'french_24l')
    voice = os.environ.get('MIRA_POCKET_VOICE', 'estelle')
    threads = max(1, int(os.environ.get('MIRA_POCKET_THREADS', '2')))
    temperature = float(os.environ.get('MIRA_POCKET_TEMPERATURE', '0.7'))
    torch.set_num_threads(threads)

    model = TTSModel.load_model(
        language=language,
        temp=temperature,
        quantize=False,
    )
    voice_state = model.get_state_for_audio_prompt(voice)
    audio = (
        model.generate_audio(voice_state, DEMO_ANSWER)
        .detach().float().cpu().numpy().reshape(-1).astype('float32')
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_wav(args.output, audio, model.sample_rate)
    duration = len(audio) / model.sample_rate
    print(
        f'Voix de démonstration Pocket TTS/{voice} : '
        f'{duration:.2f}s → {args.output}'
    )


if __name__ == '__main__':
    main()
