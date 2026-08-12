import time

import numpy as np
import openwakeword
import rclpy
import sounddevice as sd
from openwakeword.model import Model
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import Bool, Int16MultiArray, String

SAMPLE_RATE = 16000
CHUNK_SAMPLES = 1280  # 80ms @ 16kHz, taille attendue par openWakeWord


class AudioNode(Node):
    def __init__(self):
        super().__init__('audio_node')

        self.declare_parameter('wakeword_model', 'hey_jarvis')
        self.declare_parameter('threshold', 0.3)
        self.declare_parameter('cooldown_sec', 2.0)
        self.declare_parameter('device', -1)  # -1 = périphérique par défaut
        self.declare_parameter('grace_period_sec', 15.0)
        self.declare_parameter('vad_threshold', 0.5)
        # Barge-in : que peut-on déclencher pendant que le robot réfléchit ou parle ?
        #   'off'      — rien (comportement des phases 0-6)
        #   'wakeword' — le wake word seul ; le robot se coupe, puis écoute au calme
        #   'vad'      — n'importe quelle parole ; exige une annulation d'écho en amont
        #                (scripts/enable_echo_cancel.sh), sinon le robot se coupe
        #                lui-même sur sa propre voix repiquée par le micro
        self.declare_parameter('barge_in', 'wakeword')

        wakeword_model = self.get_parameter('wakeword_model').value
        self.threshold = self.get_parameter('threshold').value
        self.cooldown_sec = self.get_parameter('cooldown_sec').value
        device = self.get_parameter('device').value
        self.grace_period_sec = self.get_parameter('grace_period_sec').value
        self.vad_threshold = self.get_parameter('vad_threshold').value
        self.barge_in = self.get_parameter('barge_in').value

        self.raw_chunk_pub = self.create_publisher(Int16MultiArray, '/robot/audio/raw_chunk', 10)
        self.wake_event_pub = self.create_publisher(Bool, '/robot/audio/wake_event', 10)
        self.agent_enabled = False
        power_qos = QoSProfile(
            depth=1,
            durability=DurabilityPolicy.TRANSIENT_LOCAL,
            reliability=ReliabilityPolicy.RELIABLE,
        )
        self.create_subscription(
            Bool, '/robot/conversation/grace_period', self.on_grace_period, 10
        )
        self.create_subscription(String, '/robot/system/state', self.on_system_state, 10)
        self.create_subscription(Bool, '/robot/system/mute', self.on_mute, 10)
        self.create_subscription(
            Bool, '/robot/system/enabled', self.on_agent_enabled, power_qos)

        self.get_logger().info(f'Chargement du modèle wake word "{wakeword_model}"...')
        self.oww_model = Model(wakeword_models=[wakeword_model], inference_framework='onnx')
        self.vad = openwakeword.VAD()
        self.last_trigger_ts = 0.0
        self.conversation_deadline = 0.0
        self.system_state = 'idle'
        self.muted = False

        self.stream = sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype='int16',
            blocksize=CHUNK_SAMPLES,
            device=None if device < 0 else device,
            callback=self._on_audio,
        )
        self.stream.start()
        self.get_logger().info('audio_node démarré (capture micro + wake word actifs)')

    def on_grace_period(self, msg):
        if self.agent_enabled and msg.data:
            self._open_conversation_window()

    def on_system_state(self, msg):
        previous_state = self.system_state
        self.system_state = msg.data
        # Le TTS publie `idle` au moment exact où le flux audio est rendu. Cette
        # transition sert de filet de sécurité si le message de période de grâce
        # envoyé par l'orchestrateur est retardé ou perdu : l'utilisateur doit
        # toujours pouvoir enchaîner après une réponse, sans redire le wake word.
        # Les transitions intermédiaires d'une réponse multi-phrases sont sans
        # danger : dès que le TTS republie `speaking`, la VAD est de nouveau bloquée.
        if (
            self.agent_enabled
            and previous_state == 'speaking'
            and self.system_state == 'idle'
        ):
            self._open_conversation_window()

    def _open_conversation_window(self):
        deadline = time.monotonic() + self.grace_period_sec
        # Plusieurs producteurs peuvent confirmer la même fin de parole (TTS puis
        # orchestrateur). Ne journaliser qu'une vraie ouverture/prolongation évite
        # les doublons tout en conservant la fenêtre la plus longue.
        extended = deadline > self.conversation_deadline + 0.05
        self.conversation_deadline = max(self.conversation_deadline, deadline)
        if extended:
            self.get_logger().info(
                f'Fenêtre de conversation ouverte ({self.grace_period_sec}s, sans wake word).')

    def on_mute(self, msg):
        self.muted = msg.data
        if self.muted:
            self.conversation_deadline = 0.0
        self.get_logger().info(f'Micro {"coupé" if self.muted else "réactivé"}.')

    def on_agent_enabled(self, msg):
        self.agent_enabled = bool(msg.data)
        if not self.agent_enabled:
            self.conversation_deadline = 0.0
        self.get_logger().info(
            f'Traitement audio {"actif" if self.agent_enabled else "suspendu"}.')

    def _on_audio(self, indata, frames, time_info, status):
        if status:
            self.get_logger().warning(f'Statut stream audio: {status}')

        if self.muted or not self.agent_enabled:
            return

        chunk = indata[:, 0].copy()

        raw_msg = Int16MultiArray()
        raw_msg.data = chunk.tolist()
        self.raw_chunk_pub.publish(raw_msg)

        now = time.monotonic()

        # Pendant que le système réfléchit ou parle, la voix du robot est repiquée par
        # le micro : la VAD s'y déclencherait en boucle et Whisper transcrirait le robot
        # lui-même. Seul le wake word, qui suppose une prononciation précise, reste
        # exploitable sans annulation d'écho — c'est le mode par défaut.
        busy = self.system_state in ('thinking', 'speaking')
        if busy and self.barge_in == 'off':
            return

        if (now - self.last_trigger_ts) < self.cooldown_sec:
            return

        predictions = self.oww_model.predict(chunk)
        score = max(predictions.values()) if predictions else 0.0

        if score >= self.threshold:
            self.last_trigger_ts = now
            self.conversation_deadline = 0.0
            suffix = ' — interruption' if busy else ''
            self.get_logger().info(f'Wake word détecté (score={score:.2f}){suffix}')
            self.wake_event_pub.publish(Bool(data=True))
            return

        if busy and self.barge_in != 'vad':
            return

        # Deux fenêtres où la parole seule suffit : la conversation en cours (15 s après
        # une réponse) et, en mode 'vad', pendant que le robot parle encore.
        in_grace = 0.0 < self.conversation_deadline and now < self.conversation_deadline
        if in_grace or busy:
            vad_score = float(self.vad.predict(chunk, frame_size=len(chunk)))
            if vad_score >= self.vad_threshold:
                self.last_trigger_ts = now
                self.conversation_deadline = 0.0
                reason = 'interruption' if busy else 'conversation continuée'
                self.get_logger().info(
                    f'Parole détectée sans wake word (VAD={vad_score:.2f}), {reason}.')
                self.wake_event_pub.publish(Bool(data=True))

    def destroy_node(self):
        self.stream.stop()
        self.stream.close()
        super().destroy_node()


def main(args=None):
    rclpy.init(args=args)
    node = AudioNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
