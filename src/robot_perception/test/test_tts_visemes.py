import pytest

from robot_perception.tts_visemes import (
    build_viseme_timeline_heuristic,
    text_to_viseme_symbols,
)


def test_french_text_is_normalized_for_pocket_visemes():
    symbols = text_to_viseme_symbols("MIRA, prête à aider !")

    assert 'ê' not in symbols
    assert 'à' not in symbols
    assert symbols[:4] == ['m', 'i', 'r', 'a']


def test_heuristic_visemes_span_the_audio_duration():
    timeline = build_viseme_timeline_heuristic(['b', 'u', 'r'], 0.8)

    assert timeline[0][1] == 'bilabial'
    assert timeline[1][1] == 'rounded'
    assert timeline[-1][2] == pytest.approx(0.8)


def test_empty_phoneme_list_returns_rest_shape():
    assert build_viseme_timeline_heuristic([], 0.4) == [
        (0.05, 'rest', 0.4),
    ]
