"""Synthèse vocale locale Piper, préemptible et synchronisée avec l'avatar."""

import os
import re
import threading
from pathlib import Path

import numpy as np
import rclpy
import sounddevice as sd
from piper import PiperVoice
from piper.config import SynthesisConfig
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from robot_msgs.action import Speak
from std_msgs.msg import Bool, Float32, String

from robot_perception.speech_markup import strip_speech_markup


# La synthèse se fait phrase par phrase afin qu'une préemption n'attende jamais la
# génération de tout un paragraphe.
SENTENCE_SPLIT = re.compile(r'(?<=[.!?…:;])\s+')

# Catégories phonétiques utilisées par l'avatar CSS. Piper fournit, lorsque le modèle
# le permet, le nombre exact d'échantillons associé à chaque phonème.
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


def build_viseme_timeline_from_alignments(phoneme_alignments, sample_rate):
    """Construit une timeline depuis les alignements réels du vocodeur Piper."""
    timeline = []
    elapsed = 0.0
    for alignment in phoneme_alignments:
        elapsed += alignment.num_samples / sample_rate
        phoneme = alignment.phoneme
        if phoneme in _IGNORER:
            continue
        timeline.append((
            _phoneme_openness(phoneme),
            _phoneme_shape(phoneme),
            elapsed,
        ))
    return timeline or [(_OPENNESS_SILENCE, _SHAPE_REPOS, elapsed)]


def build_viseme_timeline_heuristic(phonemes, duration_sec):
    """Répartit la durée réelle entre les phonèmes si l'alignement est absent."""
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


class TtsNode(Node):
    """Action `/robot/speech/speak` reposant exclusivement sur Piper local."""

    def __init__(self):
        super().__init__('tts_node')

        data_dir = Path(os.environ.get(
            'MIRA_DATA_DIR', '~/.local/share/mira')).expanduser()
        self.declare_parameter(
            'voice_model_path',
            os.environ.get(
                'MIRA_VOICE_MODEL',
                str(data_dir / 'models' / 'fr_FR-upmc-medium.onnx'),
            ),
        )
        self.declare_parameter('block_sec', 0.045)
        self.declare_parameter('fade_out_sec', 0.025)
        self.declare_parameter('speaker_id', 1)

        voice_model_path = Path(
            str(self.get_parameter('voice_model_path').value)).expanduser()
        if not voice_model_path.is_file():
            raise FileNotFoundError(
                f'Voix Piper introuvable : {voice_model_path}. '
                'Exécutez scripts/download-models.sh.')

        self.block_sec = float(self.get_parameter('block_sec').value)
        self.fade_out_sec = float(self.get_parameter('fade_out_sec').value)
        self.syn_config = SynthesisConfig(
            speaker_id=int(self.get_parameter('speaker_id').value))

        self.get_logger().info(f'Chargement voix Piper "{voice_model_path}"...')
        self.voice = PiperVoice.load(
            str(voice_model_path), include_alignments=True)
        self.sample_rate = self.voice.config.sample_rate

        # Garder la sortie ouverte évite que PulseAudio coupe le début d'une phrase.
        self.stream = sd.OutputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype='float32',
            latency='low',
        )
        self.stream.start()
        self.stream.write(np.zeros(self.sample_rate, dtype='float32'))

        self.muted = False
        self.agent_enabled = False
        self.speaking_lock = threading.Lock()
        self.active_goal = None
        self.preempt_requested = False

        self.state_pub = self.create_publisher(
            String, '/robot/system/state', 10)
        self.grace_pub = self.create_publisher(
            Bool, '/robot/conversation/grace_period', 10)
        self.level_pub = self.create_publisher(
            Float32, '/robot/speech/level', 10)
        self.viseme_pub = self.create_publisher(
            Float32, '/robot/speech/viseme', 10)
        self.viseme_shape_pub = self.create_publisher(
            String, '/robot/speech/viseme_shape', 10)

        self.create_subscription(
            Bool, '/robot/system/mute_output', self.on_mute, 10)
        power_qos = QoSProfile(
            depth=1,
            durability=DurabilityPolicy.TRANSIENT_LOCAL,
            reliability=ReliabilityPolicy.RELIABLE,
        )
        self.create_subscription(
            Bool, '/robot/system/enabled', self.on_agent_enabled, power_qos)

        group = ReentrantCallbackGroup()
        self.speak_server = ActionServer(
            self,
            Speak,
            '/robot/speech/speak',
            execute_callback=self.execute_speak,
            goal_callback=self.on_goal,
            cancel_callback=lambda goal_handle: CancelResponse.ACCEPT,
            callback_group=group,
        )

        self.get_logger().info(
            'tts_node prêt avec Piper (Action /robot/speech/speak).')

    def on_mute(self, msg):
        self.muted = msg.data
        if self.muted:
            self.preempt_requested = True

    def on_agent_enabled(self, msg):
        self.agent_enabled = bool(msg.data)
        if not self.agent_enabled:
            self.preempt_requested = True
        self.get_logger().info(
            f'Synthèse vocale {"autorisée" if self.agent_enabled else "suspendue"}.')

    def on_goal(self, goal_request):
        if not self.agent_enabled:
            return GoalResponse.REJECT
        if self.active_goal is not None:
            self.get_logger().info(
                'Nouveau goal de parole : préemption de l’énoncé en cours.')
            self.preempt_requested = True
        return GoalResponse.ACCEPT

    def execute_speak(self, goal_handle):
        plain_text = strip_speech_markup(goal_handle.request.text.strip())
        result = Speak.Result()

        if not plain_text or not self.agent_enabled:
            goal_handle.abort()
            result.completed = False
            result.spoken_text = ''
            return result

        if self.muted:
            self.get_logger().info(
                'Sortie audio coupée : réponse délivrée en texte seulement.')
            goal_handle.succeed()
            result.completed = True
            result.spoken_text = plain_text
            if not goal_handle.request.suppress_grace:
                self.grace_pub.publish(Bool(data=True))
            return result

        with self.speaking_lock:
            self.preempt_requested = False
            self.active_goal = goal_handle
            try:
                spoken, completed = self._speak_piper(goal_handle, plain_text)
            finally:
                self.active_goal = None
                self.level_pub.publish(Float32(data=0.0))
                self.viseme_pub.publish(Float32(data=0.0))
                self.viseme_shape_pub.publish(String(data=_SHAPE_REPOS))
                self.state_pub.publish(String(data='idle'))

        result.completed = completed
        result.spoken_text = strip_speech_markup(spoken)

        if completed:
            goal_handle.succeed()
            if not self.muted and not goal_handle.request.suppress_grace:
                self.grace_pub.publish(Bool(data=True))
        elif goal_handle.is_cancel_requested:
            goal_handle.canceled()
        else:
            goal_handle.abort()

        self.get_logger().info(
            f'Parole {"terminée" if completed else "coupée"} : "{spoken[:70]}"')
        return result

    def _stopping(self, goal_handle):
        return (
            not self.agent_enabled
            or goal_handle.is_cancel_requested
            or self.preempt_requested
            or self.muted
        )

    def _speak_piper(self, goal_handle, text):
        self.state_pub.publish(String(data='speaking'))

        sentences = [sentence for sentence in SENTENCE_SPLIT.split(text)
                     if sentence.strip()]
        total_chars = sum(len(sentence) for sentence in sentences) or 1
        spoken_parts = []
        block = max(1, int(self.sample_rate * self.block_sec))

        for sentence in sentences:
            if self._stopping(goal_handle):
                return self._join(spoken_parts, cut=True), False

            try:
                chunks = list(self.voice.synthesize(
                    sentence,
                    syn_config=self.syn_config,
                    include_alignments=True,
                ))
            except Exception as exc:
                self.get_logger().error(f'Erreur synthèse Piper : {exc}')
                return self._join(spoken_parts, cut=True), False
            if not chunks:
                continue

            audio = np.concatenate([
                chunk.audio_float_array for chunk in chunks
            ]).astype('float32')
            peak = float(np.abs(audio).max()) or 1.0
            viseme_timeline = self._viseme_timeline(chunks)
            viseme_index = 0

            for start in range(0, len(audio), block):
                segment = audio[start:start + block]
                if self._stopping(goal_handle):
                    self._fade_out(segment)
                    spoken_parts.append(self._truncate(
                        sentence, start / max(1, len(audio))))
                    return self._join(spoken_parts, cut=True), False

                rms = float(np.sqrt(np.mean(segment ** 2)))
                self.level_pub.publish(Float32(
                    data=min(1.0, (rms / peak) * 3.0)))

                elapsed = start / self.sample_rate
                while (
                    viseme_index < len(viseme_timeline) - 1
                    and elapsed >= viseme_timeline[viseme_index][2]
                ):
                    viseme_index += 1
                if viseme_timeline:
                    openness, shape, _ = viseme_timeline[viseme_index]
                    self.viseme_pub.publish(Float32(data=openness))
                    self.viseme_shape_pub.publish(String(data=shape))

                self.stream.write(segment)

            spoken_parts.append(sentence)
            feedback = Speak.Feedback()
            feedback.spoken_text = self._join(spoken_parts, cut=False)
            feedback.progress = min(
                1.0, len(feedback.spoken_text) / total_chars)
            goal_handle.publish_feedback(feedback)

        return self._join(spoken_parts, cut=False), True

    def _viseme_timeline(self, chunks):
        timeline = []
        offset = 0.0
        for chunk in chunks:
            duration = len(chunk.audio_float_array) / self.sample_rate
            if chunk.phoneme_alignments is not None:
                chunk_timeline = build_viseme_timeline_from_alignments(
                    chunk.phoneme_alignments, self.sample_rate)
            else:
                chunk_timeline = build_viseme_timeline_heuristic(
                    chunk.phonemes, duration)
            timeline.extend(
                (openness, shape, offset + end)
                for openness, shape, end in chunk_timeline
            )
            offset += duration
        return timeline

    def _fade_out(self, segment):
        n = min(len(segment), int(self.sample_rate * self.fade_out_sec))
        if n <= 0:
            return
        try:
            self.stream.write(
                segment[:n] * np.linspace(1.0, 0.0, n, dtype='float32'))
        except Exception:
            pass
        self.level_pub.publish(Float32(data=0.0))
        self.viseme_pub.publish(Float32(data=0.0))
        self.viseme_shape_pub.publish(String(data=_SHAPE_REPOS))

    @staticmethod
    def _truncate(sentence, fraction):
        cut = int(len(sentence) * fraction)
        if cut <= 0:
            return ''
        head = sentence[:cut]
        if ' ' in head and cut < len(sentence):
            head = head[:head.rfind(' ')]
        return head

    @staticmethod
    def _join(parts, cut):
        text = ' '.join(part for part in parts if part).strip()
        if cut and text:
            text += '…'
        return text

    def destroy_node(self):
        self.stream.stop()
        self.stream.close()
        super().destroy_node()


def main(args=None):
    rclpy.init(args=args)
    node = TtsNode()
    executor = MultiThreadedExecutor()
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
