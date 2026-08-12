import itertools
import json
import threading
import time
from types import SimpleNamespace

from robot_msgs.msg import TaskStatus
from rclpy.action import GoalResponse

from robot_perception import interrupt_policy, orchestrator_node
from robot_perception.audio_node import AudioNode
from robot_perception.attention_node import AttentionNode
from robot_perception.cognition_node import CognitionNode
from robot_perception.orchestrator_node import (
    OrchestratorNode, Task, ready_speech_segments,
)
from robot_perception.ui_bridge_node import UiBridgeNode


class Recorder:
    def __init__(self):
        self.items = []

    def publish(self, item):
        self.items.append(item)


class Logger:
    def __init__(self):
        self.lines = []

    def info(self, line):
        self.lines.append(line)


def test_wake_word_does_not_cancel_before_transcription():
    logger = Logger()
    cancelled = []
    node = SimpleNamespace(
        enabled=True,
        lock=threading.Condition(),
        active=Task('active', TaskStatus.PRIORITY_USER_TASK, 'question', state='speaking'),
        pending_barge_in=None,
        _last_feedback_spoken='début de réponse',
        get_logger=lambda: logger,
        _cancel_active=lambda reason: cancelled.append(reason),
    )

    OrchestratorNode.on_wake_event(node, SimpleNamespace(data=True))

    assert cancelled == []
    assert node.pending_barge_in['text'] == 'question'
    assert any('transcription avant décision' in line for line in logger.lines)


def test_low_confidence_transcript_is_not_addressed():
    logger = Logger()
    publisher = Recorder()
    node = SimpleNamespace(
        awaiting=True,
        min_transcript_confidence=0.45,
        addressed_pub=publisher,
        last_speaker_id='',
        get_logger=lambda: logger,
    )

    AttentionNode.on_transcript(
        node, SimpleNamespace(text='Au revoir.', confidence=0.30))

    assert node.awaiting is False
    assert publisher.items == []
    assert any('Transcription rejetée' in line for line in logger.lines)


def _orchestrator_stub(route):
    enqueued = []
    cancelled = []
    active = Task(
        'active', TaskStatus.PRIORITY_USER_TASK, 'Explique le moteur thermique.',
        state='speaking')
    node = SimpleNamespace(
        enabled=True,
        submit_lock=threading.Lock(),
        lock=threading.Condition(),
        active=active,
        pending_barge_in=None,
        barge_in_context_sec=15.0,
        counter=itertools.count(),
        _route=lambda current, new, spoken='': route,
        _spoken_so_far=lambda: 'Un moteur thermique',
        _enqueue=lambda task: enqueued.append(task),
        _cancel_active=lambda reason: cancelled.append(reason),
        _request_stop=lambda reason: cancelled.append(reason),
        get_logger=lambda: Logger(),
    )
    return node, enqueued, cancelled


def test_stopped_orchestrator_ignores_all_conversation_inputs():
    node = SimpleNamespace(
        enabled=False,
        last_transcript_text='ancien',
        last_transcript_ts=1.0,
        last_speaker_id='personne',
        lock=threading.Condition(),
        active=None,
        pending_barge_in=None,
    )

    OrchestratorNode.on_transcript(
        node, SimpleNamespace(text='information privée', speaker_id='ui'))
    OrchestratorNode.on_wake_event(node, SimpleNamespace(data=True))

    assert node.last_transcript_text == 'ancien'
    assert node.last_transcript_ts == 1.0
    assert node.pending_barge_in is None


def test_power_off_cancels_work_and_mutes_input_and_output():
    enabled_pub = Recorder()
    input_mute_pub = Recorder()
    output_mute_pub = Recorder()
    state_pub = Recorder()
    stopped = []
    node = SimpleNamespace(
        enabled=True,
        lock=threading.Condition(),
        last_transcript_text='secret',
        last_transcript_ts=10.0,
        last_speaker_id='ui',
        pending_barge_in={'text': 'secret'},
        last_cut={'text': 'secret'},
        enabled_pub=enabled_pub,
        input_mute_pub=input_mute_pub,
        output_mute_pub=output_mute_pub,
        state_pub=state_pub,
        _request_stop=stopped.append,
        _publish_scheduler=lambda: None,
        get_logger=lambda: Logger(),
    )

    OrchestratorNode.on_power(node, SimpleNamespace(data=False))

    assert node.enabled is False
    assert node.last_transcript_text == ''
    assert stopped == ['mise à l’arrêt de l’agent']
    assert enabled_pub.items[-1].data is False
    assert input_mute_pub.items[-1].data is True
    assert output_mute_pub.items[-1].data is True
    assert state_pub.items[-1].data == 'stopped'


def test_start_queues_a_direct_tts_greeting_without_llm_dialogue():
    queued = []
    node = SimpleNamespace(
        enabled=True,
        start_greeting='Bonjour, je suis prête.',
        counter=itertools.count(),
        _enqueue=queued.append,
    )

    OrchestratorNode._queue_start_greeting(node)

    assert len(queued) == 1
    assert queued[0].kind == 'greeting'
    assert queued[0].speaker_id == 'system'
    assert queued[0].text == 'Bonjour, je suis prête.'


def test_audio_reopens_active_listening_when_speech_finishes(monkeypatch):
    logger = Logger()
    node = SimpleNamespace(
        agent_enabled=True,
        system_state='speaking',
        grace_period_sec=15.0,
        conversation_deadline=0.0,
        get_logger=lambda: logger,
        _open_conversation_window=lambda: AudioNode._open_conversation_window(node),
    )
    monkeypatch.setattr('robot_perception.audio_node.time.monotonic', lambda: 100.0)

    AudioNode.on_system_state(node, SimpleNamespace(data='idle'))

    assert node.conversation_deadline == 115.0
    assert any('Fenêtre de conversation ouverte' in line for line in logger.lines)


def test_audio_does_not_reopen_active_listening_while_agent_is_stopped():
    node = SimpleNamespace(
        agent_enabled=False,
        system_state='speaking',
        grace_period_sec=15.0,
        conversation_deadline=0.0,
        get_logger=lambda: Logger(),
        _open_conversation_window=lambda: AudioNode._open_conversation_window(node),
    )

    AudioNode.on_system_state(node, SimpleNamespace(data='idle'))

    assert node.conversation_deadline == 0.0


def test_cognition_rejects_direct_goals_while_stopped():
    node = SimpleNamespace(
        agent_enabled=False,
        active_goal=None,
        get_logger=lambda: Logger(),
    )

    assert CognitionNode.on_goal(node, SimpleNamespace()) == GoalResponse.REJECT


def test_ui_power_message_only_publishes_the_requested_mode():
    power_pub = Recorder()
    node = SimpleNamespace(
        agent_enabled=False,
        power_pub=power_pub,
        get_logger=lambda: Logger(),
    )

    UiBridgeNode._handle_client_message(
        node, json.dumps({'type': 'power', 'enabled': True}))

    assert power_pub.items[-1].data is True


def test_ui_bridge_accepts_only_the_configured_token():
    node = SimpleNamespace(ws_token='demo-secret')
    allowed = SimpleNamespace(request=SimpleNamespace(path='/?token=demo-secret'))
    rejected = SimpleNamespace(request=SimpleNamespace(path='/?token=wrong'))

    assert UiBridgeNode._authorized(node, allowed) is True
    assert UiBridgeNode._authorized(node, rejected) is False


def test_ui_bridge_without_token_accepts_local_clients():
    node = SimpleNamespace(ws_token='')

    assert UiBridgeNode._authorized(node, SimpleNamespace()) is True


def test_related_transcript_replans_and_preempts():
    node, enqueued, cancelled = _orchestrator_stub(route='related')

    OrchestratorNode._admit(node, 'Non, plutôt le moteur électrique.', 'user')

    assert enqueued[0].priority == TaskStatus.PRIORITY_USER_INTERRUPT
    assert enqueued[0].prior_text == 'Explique le moteur thermique.'
    assert cancelled == ['adaptation']


def test_independent_transcript_is_queued_without_preemption():
    node, enqueued, cancelled = _orchestrator_stub(route='independent')

    OrchestratorNode._admit(node, 'Quelle heure est-il ?', 'user')

    assert enqueued[0].priority == TaskStatus.PRIORITY_USER_TASK
    assert cancelled == []


def test_noise_transcript_is_ignored_without_preemption_or_queue():
    node, enqueued, cancelled = _orchestrator_stub(route='ignore')

    OrchestratorNode._admit(node, 'euh le de la...', 'user')

    assert enqueued == []
    assert cancelled == []


def test_noise_is_still_ignored_if_speech_finished_during_stt():
    node, enqueued, cancelled = _orchestrator_stub(route='ignore')
    node.active = None
    node.pending_barge_in = {
        'text': 'Explique le moteur thermique.',
        'spoken': 'Un moteur',
        'ts': time.monotonic(),
    }

    OrchestratorNode._admit(node, 'euh le de la...', 'user')

    assert enqueued == []
    assert cancelled == []


def test_semantic_router_parses_all_three_actions():
    assert interrupt_policy.route(
        None, '', 'Explique le moteur thermique',
        'Non, plutôt le moteur électrique') == 'related'
    assert interrupt_policy.route(
        None, '', 'Explique le moteur thermique',
        'Quelle heure est-il ?') == 'independent'
    assert interrupt_policy.route(
        None, '', 'avant', 'portion déjà dite',
        'portion déjà dite') == 'ignore'


def test_noise_filter_keeps_short_clear_commands():
    assert interrupt_policy.is_probable_noise('euh le de la...') is True
    assert interrupt_policy.is_probable_noise('Stop') is False
    assert interrupt_policy.is_probable_noise('Continue') is False


def test_completed_llm_sentences_are_emitted_once():
    segments, consumed = ready_speech_segments(
        'Bonjour. Voici une phrase encore incomplète')
    assert segments == ['Bonjour.']

    segments, consumed = ready_speech_segments(
        'Bonjour. Voici une phrase complète ! Et la suite', consumed)
    assert segments == ['Voici une phrase complète !']

    segments, consumed = ready_speech_segments(
        'Bonjour. Voici une phrase complète ! Et la suite arrive.', consumed)
    assert segments == ['Et la suite arrive.']


def test_unfinished_llm_text_stays_buffered():
    segments, consumed = ready_speech_segments(
        'Cette réponse ne doit pas encore être prononcée')

    assert segments == []
    assert consumed == 0


def test_action_timeout_tracks_inactivity_instead_of_total_duration(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(orchestrator_node.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(
        orchestrator_node.time, 'sleep',
        lambda duration: clock.__setitem__(0, clock[0] + 1.0))

    future = SimpleNamespace(
        done=lambda: clock[0] >= 5.0,
        result=lambda: 'terminé')

    result = OrchestratorNode._wait_future(
        future,
        timeout=2.0,
        progress_at=lambda: 4.0 if clock[0] >= 4.0 else (
            2.0 if clock[0] >= 2.0 else 0.0))

    assert result == 'terminé'
    assert clock[0] == 5.0
