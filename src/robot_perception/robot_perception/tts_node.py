"""Synthèse Pocket TTS locale, préemptible et synchronisée avec l'avatar."""

import os
import re
import threading

# Hugging Face respecte HF_HOME. Le launcher l'initialise aussi, mais cette
# valeur de secours garde les poids hors du dépôt lors d'un lancement ROS direct.
_MIRA_DATA_DIR = os.path.expanduser(
    os.environ.get('MIRA_DATA_DIR', '~/.local/share/mira'))
os.environ.setdefault(
    'HF_HOME', os.path.join(_MIRA_DATA_DIR, 'models', 'huggingface'))

import numpy as np
import rclpy
import sounddevice as sd
import torch
from pocket_tts import TTSModel
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from robot_msgs.action import Speak
from std_msgs.msg import Bool, Float32, String

from robot_perception.speech_markup import strip_speech_markup
from robot_perception.tts_visemes import (
    SHAPE_REST,
    build_viseme_timeline_heuristic,
    text_to_viseme_symbols,
)


# La synthèse se fait phrase par phrase afin qu'une préemption n'attende jamais la
# génération de tout un paragraphe.
SENTENCE_SPLIT = re.compile(r'(?<=[.!?…:;])\s+')

class TtsNode(Node):
    """Action `/robot/speech/speak` reposant sur Pocket TTS en local."""

    def __init__(self):
        super().__init__('tts_node')

        self.declare_parameter(
            'pocket_language', os.environ.get(
                'MIRA_POCKET_LANGUAGE', 'french_24l'))
        self.declare_parameter(
            'pocket_voice', os.environ.get('MIRA_POCKET_VOICE', 'estelle'))
        self.declare_parameter(
            'pocket_threads', int(os.environ.get('MIRA_POCKET_THREADS', '2')))
        self.declare_parameter(
            'pocket_temperature', float(os.environ.get(
                'MIRA_POCKET_TEMPERATURE', '0.7')))
        self.declare_parameter(
            'pocket_quantize',
            os.environ.get('MIRA_POCKET_QUANTIZE', 'false').lower()
            in {'1', 'true', 'yes'},
        )
        self.declare_parameter('block_sec', 0.045)
        self.declare_parameter('fade_out_sec', 0.025)

        self.block_sec = float(self.get_parameter('block_sec').value)
        self.fade_out_sec = float(self.get_parameter('fade_out_sec').value)
        threads = max(1, int(self.get_parameter('pocket_threads').value))
        language = str(self.get_parameter('pocket_language').value)
        voice = str(self.get_parameter('pocket_voice').value)
        temperature = float(
            self.get_parameter('pocket_temperature').value)
        quantize = bool(self.get_parameter('pocket_quantize').value)
        torch.set_num_threads(threads)

        self.get_logger().info(
            f'Chargement Pocket TTS {language}, voix {voice}, '
            f'{threads} threads CPU...')
        self.voice = TTSModel.load_model(
            language=language,
            temp=temperature,
            quantize=quantize,
        )
        self.voice_state = self.voice.get_state_for_audio_prompt(voice)
        self.sample_rate = self.voice.sample_rate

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
            f'tts_node prêt avec Pocket TTS/{voice} '
            '(Action /robot/speech/speak).')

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
                spoken, completed = self._speak_pocket(goal_handle, plain_text)
            finally:
                self.active_goal = None
                self.level_pub.publish(Float32(data=0.0))
                self.viseme_pub.publish(Float32(data=0.0))
                self.viseme_shape_pub.publish(String(data=SHAPE_REST))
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

    def _speak_pocket(self, goal_handle, text):
        self.state_pub.publish(String(data='speaking'))

        sentences = [sentence for sentence in SENTENCE_SPLIT.split(text)
                     if sentence.strip()]
        total_chars = sum(len(sentence) for sentence in sentences) or 1
        spoken_parts = []
        block = max(1, int(self.sample_rate * self.block_sec))

        for sentence in sentences:
            if self._stopping(goal_handle):
                return self._join(spoken_parts, cut=True), False

            estimated_duration = max(0.8, len(sentence) / 14.0)
            viseme_timeline = build_viseme_timeline_heuristic(
                text_to_viseme_symbols(sentence), estimated_duration)
            viseme_index = 0
            samples_played = 0
            running_peak = 0.05
            audio_stream = None
            try:
                audio_stream = self.voice.generate_audio_stream(
                    self.voice_state, sentence)
                for chunk in audio_stream:
                    audio = (
                        chunk.detach().float().cpu().numpy().reshape(-1)
                        .astype('float32', copy=False))
                    if audio.size == 0:
                        continue
                    running_peak = max(
                        running_peak, float(np.abs(audio).max()))

                    for start in range(0, len(audio), block):
                        segment = audio[start:start + block]
                        if self._stopping(goal_handle):
                            self._fade_out(segment)
                            fraction = min(
                                1.0,
                                (samples_played / self.sample_rate)
                                / estimated_duration,
                            )
                            spoken_parts.append(self._truncate(
                                sentence, fraction))
                            return self._join(spoken_parts, cut=True), False

                        rms = float(np.sqrt(np.mean(segment ** 2)))
                        level = min(1.0, (rms / running_peak) * 3.0)
                        self.level_pub.publish(Float32(data=level))

                        elapsed = samples_played / self.sample_rate
                        while (
                            viseme_index < len(viseme_timeline) - 1
                            and elapsed >= viseme_timeline[viseme_index][2]
                        ):
                            viseme_index += 1
                        if viseme_timeline:
                            openness, shape, _ = viseme_timeline[viseme_index]
                            self.viseme_pub.publish(Float32(
                                data=min(1.0, openness * max(0.18, level))))
                            self.viseme_shape_pub.publish(String(data=shape))

                        self.stream.write(segment)
                        samples_played += len(segment)
            except Exception as exc:
                self.get_logger().error(f'Erreur Pocket TTS : {exc}')
                return self._join(spoken_parts, cut=True), False
            finally:
                if audio_stream is not None and hasattr(audio_stream, 'close'):
                    audio_stream.close()

            spoken_parts.append(sentence)
            feedback = Speak.Feedback()
            feedback.spoken_text = self._join(spoken_parts, cut=False)
            feedback.progress = min(
                1.0, len(feedback.spoken_text) / total_chars)
            goal_handle.publish_feedback(feedback)

        return self._join(spoken_parts, cut=False), True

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
        self.viseme_shape_pub.publish(String(data=SHAPE_REST))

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
