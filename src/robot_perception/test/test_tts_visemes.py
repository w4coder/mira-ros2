from types import SimpleNamespace

import pytest

from robot_perception.tts_node import (
    build_viseme_timeline_from_alignments,
    build_viseme_timeline_heuristic,
)


def test_aligned_visemes_follow_piper_sample_durations():
    alignments = [
        SimpleNamespace(phoneme='m', num_samples=100),
        SimpleNamespace(phoneme='a', num_samples=200),
    ]

    timeline = build_viseme_timeline_from_alignments(alignments, 1000)

    assert timeline[0][0] == pytest.approx(0.0)
    assert timeline[0][1] == 'bilabial'
    assert timeline[0][2] == pytest.approx(0.1)
    assert timeline[1][0] == pytest.approx(0.75)
    assert timeline[1][1] == 'spread'
    assert timeline[1][2] == pytest.approx(0.3)


def test_heuristic_visemes_span_the_audio_duration():
    timeline = build_viseme_timeline_heuristic(['b', 'u', 'r'], 0.8)

    assert timeline[0][1] == 'bilabial'
    assert timeline[1][1] == 'rounded'
    assert timeline[-1][2] == pytest.approx(0.8)


def test_empty_phoneme_list_returns_rest_shape():
    assert build_viseme_timeline_heuristic([], 0.4) == [
        (0.05, 'rest', 0.4),
    ]
