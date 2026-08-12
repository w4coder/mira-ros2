import os
import threading
import time

import numpy as np
import rclpy
from faster_whisper import WhisperModel
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from robot_msgs.msg import Transcript
from std_msgs.msg import Bool, Int16MultiArray, String

SAMPLE_RATE = 16000
CHUNK_SAMPLES = 1280
CHUNK_DURATION = CHUNK_SAMPLES / SAMPLE_RATE  # 0.08s

# Hallucinations connues de Whisper sur du silence/bruit (générées par les habitudes
# de sous-titrage de son corpus d'entraînement) — on rejette si le texte matche.
HALLUCINATION_PATTERNS = [
    'sous-titres réalisés par',
    'sous-titres par la communauté',
    'amara.org',
    "n'oubliez pas de vous abonner",
    'merci d\'avoir regardé',
    'merci de vous abonner',
    'sous-titrage st\' 501',
    'www.zoom.fr',
]


class SttNode(Node):
    def __init__(self):
        super().__init__('stt_node')

        self.declare_parameter('model_size', 'small')
        self.declare_parameter('device', os.environ.get('MIRA_STT_DEVICE', 'cpu'))
        self.declare_parameter('device_index', int(os.environ.get('MIRA_STT_DEVICE_INDEX', '0')))
        self.declare_parameter('compute_type', os.environ.get('MIRA_STT_COMPUTE_TYPE', 'int8'))
        self.declare_parameter('language', 'fr')
        self.declare_parameter('silence_threshold_rms', 320.0)
        self.declare_parameter('silence_duration_sec', 1.0)
        self.declare_parameter('min_listen_sec', 0.5)
        self.declare_parameter('max_listen_sec', 10.0)
        self.declare_parameter('min_speech_rms', 340.0)

        self.language = self.get_parameter('language').value
        self.silence_threshold_rms = self.get_parameter('silence_threshold_rms').value
        self.silence_chunks_needed = max(
            1, int(self.get_parameter('silence_duration_sec').value / CHUNK_DURATION)
        )
        self.min_listen_sec = self.get_parameter('min_listen_sec').value
        self.max_listen_sec = self.get_parameter('max_listen_sec').value
        self.min_speech_rms = self.get_parameter('min_speech_rms').value

        model_size = self.get_parameter('model_size').value
        device = self.get_parameter('device').value
        device_index = self.get_parameter('device_index').value
        compute_type = self.get_parameter('compute_type').value

        self.get_logger().info(
            f'Chargement Whisper "{model_size}" ({device}:{device_index}, {compute_type})...'
        )
        self.model = WhisperModel(
            model_size, device=device, device_index=device_index, compute_type=compute_type
        )
        self.get_logger().info('Modèle STT chargé.')

        self.transcript_pub = self.create_publisher(Transcript, '/robot/audio/transcript', 10)
        self.state_pub = self.create_publisher(String, '/robot/system/state', 10)
        self.agent_enabled = False
        power_qos = QoSProfile(
            depth=1,
            durability=DurabilityPolicy.TRANSIENT_LOCAL,
            reliability=ReliabilityPolicy.RELIABLE,
        )

        self.create_subscription(Bool, '/robot/audio/wake_event', self.on_wake_event, 10)
        self.create_subscription(
            Int16MultiArray, '/robot/audio/raw_chunk', self.on_audio_chunk, 10
        )
        self.create_subscription(String, '/robot/system/state', self.on_system_state, 10)
        self.create_subscription(
            Bool, '/robot/system/enabled', self.on_agent_enabled, power_qos)

        self.listening = False
        self.transcribing = False
        self.buffer = []
        self.silence_chunks = 0
        self.listen_start = 0.0
        self.system_state = 'idle'
        self.preserve_speaking_state = False

        self.get_logger().info('stt_node prêt (en attente de wake_event).')

    def on_wake_event(self, msg):
        if not self.agent_enabled or not msg.data or self.listening or self.transcribing:
            return
        # Lors d'un barge-in, le robot continue de parler jusqu'à ce que le texte soit
        # compris et routé. Ne pas remplacer son état `speaking` par `listening` ou
        # `thinking`, sinon l'UI et audio_node croiraient à tort que le TTS est fini.
        self.preserve_speaking_state = self.system_state == 'speaking'
        self.listening = True
        self.buffer = []
        self.silence_chunks = 0
        self.listen_start = time.monotonic()
        if not self.preserve_speaking_state:
            self.state_pub.publish(String(data='listening'))
        self.get_logger().info('Écoute démarrée...')

    def on_system_state(self, msg):
        self.system_state = msg.data

    def on_agent_enabled(self, msg):
        self.agent_enabled = bool(msg.data)
        if not self.agent_enabled:
            self.listening = False
            self.buffer = []
            self.silence_chunks = 0
            self.preserve_speaking_state = False
        self.get_logger().info(
            f'Transcription {"active" if self.agent_enabled else "suspendue"}.')

    def on_audio_chunk(self, msg):
        if not self.agent_enabled or not self.listening:
            return

        chunk = np.array(msg.data, dtype=np.int16)
        self.buffer.append(chunk)

        elapsed = time.monotonic() - self.listen_start
        rms = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))

        if elapsed < self.min_listen_sec:
            self.silence_chunks = 0
        elif rms < self.silence_threshold_rms:
            self.silence_chunks += 1
        else:
            self.silence_chunks = 0

        if self.silence_chunks >= self.silence_chunks_needed or elapsed >= self.max_listen_sec:
            self._stop_and_transcribe()

    def _stop_and_transcribe(self):
        if not self.agent_enabled:
            self.listening = False
            self.buffer = []
            return
        self.listening = False
        self.transcribing = True
        audio_buffer = self.buffer
        self.buffer = []
        if not self.preserve_speaking_state:
            self.state_pub.publish(String(data='thinking'))
        self.get_logger().info(f'Écoute terminée ({len(audio_buffer)} chunks), transcription...')
        threading.Thread(target=self._transcribe, args=(audio_buffer,), daemon=True).start()

    def _publish_idle_if_owned(self):
        if not self.agent_enabled:
            return
        if not self.preserve_speaking_state:
            self.state_pub.publish(String(data='idle'))

    def _transcribe(self, audio_buffer):
        try:
            if not self.agent_enabled:
                return
            audio_int16 = np.concatenate(audio_buffer)
            speech_rms = float(np.sqrt(np.mean(audio_int16.astype(np.float32) ** 2)))

            if speech_rms < self.min_speech_rms:
                self.get_logger().info(
                    f'Audio quasi silencieux (rms={speech_rms:.0f}), transcription ignorée.'
                )
                self._publish_idle_if_owned()
                return

            audio = audio_int16.astype(np.float32) / 32768.0
            segments, info = self.model.transcribe(audio, language=self.language, beam_size=5)

            texts = []
            confidences = []
            for seg in segments:
                texts.append(seg.text.strip())
                confidences.append(float(np.exp(seg.avg_logprob)))

            text = ' '.join(t for t in texts if t).strip()
            confidence = float(np.mean(confidences)) if confidences else 0.0

            if not self.agent_enabled:
                return

            if not text:
                self.get_logger().info('Transcription vide (silence ou bruit).')
                self._publish_idle_if_owned()
                return

            text_lower = text.lower()
            if any(pattern in text_lower for pattern in HALLUCINATION_PATTERNS):
                self.get_logger().info(f'Hallucination Whisper détectée et rejetée: "{text}"')
                self._publish_idle_if_owned()
                return

            msg = Transcript()
            msg.header.stamp = self.get_clock().now().to_msg()
            msg.header.frame_id = 'mic'
            msg.text = text
            msg.confidence = confidence
            msg.speaker_id = ''
            msg.language = info.language
            self.transcript_pub.publish(msg)
            self.get_logger().info(f'Transcript: "{text}" (confidence={confidence:.2f})')
        except Exception as exc:
            self.get_logger().error(f'Erreur transcription: {exc}')
        finally:
            self.transcribing = False
            self.preserve_speaking_state = False


def main(args=None):
    rclpy.init(args=args)
    node = SttNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
