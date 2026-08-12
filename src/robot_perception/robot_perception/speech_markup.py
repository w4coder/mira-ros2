"""Validation des indications expressives destinées uniquement au moteur vocal."""

import re


SPEECH_CUE_RE = re.compile(r'\[[^\[\]\r\n]{1,80}\]')
_SPACE_BEFORE_PUNCTUATION_RE = re.compile(r'\s+([,.;:!?…])')


def strip_speech_markup(text):
    """Retire les balises Fish tout en conservant une phrase naturelle."""
    clean = SPEECH_CUE_RE.sub('', str(text or ''))
    clean = re.sub(r'\s+', ' ', clean)
    clean = _SPACE_BEFORE_PUNCTUATION_RE.sub(r'\1', clean)
    return clean.strip()


def validate_speech_markup(markup, response_text, max_cues=3):
    """N'accepte des balises que si le texte parlé reste strictement identique.

    Le modèle n'a donc pas deux occasions de formuler une réponse différente : le
    champ vocal peut seulement insérer quelques indications entre crochets dans le
    texte déjà destiné à l'interface.
    """
    response_text = str(response_text or '').strip()
    candidate = str(markup or '').strip()
    if not candidate:
        return response_text

    cues = SPEECH_CUE_RE.findall(candidate)
    if len(cues) > max_cues or '[' in SPEECH_CUE_RE.sub('', candidate) \
            or ']' in SPEECH_CUE_RE.sub('', candidate):
        return response_text
    if strip_speech_markup(candidate) != strip_speech_markup(response_text):
        return response_text
    return candidate
