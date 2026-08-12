"""Conversion légère du texte en visèmes pour l'avatar de MIRA."""

_VOYELLE_OUVERTE = frozenset('aɑɛe')
_VOYELLE_ARRONDIE = frozenset('uoɔyøœ')
_SEMI_VOYELLE_ARRONDIE = frozenset('wɥ')
_BILABIALE = frozenset('pbm')
_SILENCE = frozenset(' ,.?!:;…\n\t^')
_IGNORER = frozenset('ˈˌ̃')

_OPENNESS_BILABIALE = 0.0
_OPENNESS_SILENCE = 0.05
_OPENNESS_ARRONDIE = 0.3
_OPENNESS_MOYENNE = 0.45
_OPENNESS_OUVERTE = 0.75

_SHAPE_BILABIALE = 'bilabial'
_SHAPE_ARRONDIE = 'rounded'
_SHAPE_ETIREE = 'spread'
_SHAPE_REPOS = 'rest'

_POIDS_VOYELLE = 1.3
_POIDS_CONSONNE = 0.8
_POIDS_SILENCE = 1.5


def _phoneme_openness(phoneme):
    if phoneme in _VOYELLE_OUVERTE:
        return _OPENNESS_OUVERTE
    if phoneme in _VOYELLE_ARRONDIE or phoneme in _SEMI_VOYELLE_ARRONDIE:
        return _OPENNESS_ARRONDIE
    if phoneme in _BILABIALE:
        return _OPENNESS_BILABIALE
    if phoneme in _SILENCE:
        return _OPENNESS_SILENCE
    return _OPENNESS_MOYENNE


def _phoneme_shape(phoneme):
    if phoneme in _BILABIALE:
        return _SHAPE_BILABIALE
    if phoneme in _VOYELLE_ARRONDIE or phoneme in _SEMI_VOYELLE_ARRONDIE:
        return _SHAPE_ARRONDIE
    if phoneme in _SILENCE:
        return _SHAPE_REPOS
    return _SHAPE_ETIREE


def _phoneme_weight(phoneme):
    if phoneme in _VOYELLE_OUVERTE or phoneme in _VOYELLE_ARRONDIE:
        return _POIDS_VOYELLE
    if phoneme in _SILENCE:
        return _POIDS_SILENCE
    return _POIDS_CONSONNE


def build_viseme_timeline_heuristic(phonemes, duration_sec):
    """Répartit la durée estimée entre les symboles du texte."""
    usable = [phoneme for phoneme in phonemes if phoneme not in _IGNORER]
    if not usable or duration_sec <= 0:
        return [(_OPENNESS_SILENCE, _SHAPE_REPOS, duration_sec)]

    weights = [_phoneme_weight(phoneme) for phoneme in usable]
    total_weight = sum(weights) or 1.0
    timeline = []
    elapsed = 0.0
    for phoneme, weight in zip(usable, weights):
        elapsed += duration_sec * (weight / total_weight)
        timeline.append((
            _phoneme_openness(phoneme),
            _phoneme_shape(phoneme),
            elapsed,
        ))
    return timeline


def text_to_viseme_symbols(text):
    """Convertit suffisamment le français écrit pour animer la bouche."""
    normalized = str(text or '').lower()
    substitutions = str.maketrans({
        'à': 'a', 'â': 'a', 'ä': 'a', 'é': 'e', 'è': 'e', 'ê': 'e',
        'ë': 'e', 'î': 'i', 'ï': 'i', 'ô': 'o', 'ö': 'o', 'ù': 'u',
        'û': 'u', 'ü': 'u', 'ÿ': 'y', 'ç': 's', "'": ' ', '-': ' ',
    })
    return [character for character in normalized.translate(substitutions)
            if character.isalpha() or character in _SILENCE]


SHAPE_REST = _SHAPE_REPOS
