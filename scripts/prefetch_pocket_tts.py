#!/usr/bin/env python3
"""Précharge le modèle Pocket TTS et la voix utilisés par MIRA."""

import os

import torch
from pocket_tts import TTSModel


def main():
    language = os.environ.get('MIRA_POCKET_LANGUAGE', 'french_24l')
    voice = os.environ.get('MIRA_POCKET_VOICE', 'estelle')
    threads = max(1, int(os.environ.get('MIRA_POCKET_THREADS', '2')))
    temperature = float(os.environ.get('MIRA_POCKET_TEMPERATURE', '0.7'))

    torch.set_num_threads(threads)
    print(f'Chargement Pocket TTS {language}, voix {voice}...')
    model = TTSModel.load_model(
        language=language,
        temp=temperature,
        quantize=False,
    )
    model.get_state_for_audio_prompt(voice)
    print(f'Pocket TTS prêt à {model.sample_rate} Hz.')


if __name__ == '__main__':
    main()
