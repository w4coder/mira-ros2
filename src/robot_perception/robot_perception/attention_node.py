import time

import rclpy
from rclpy.node import Node
from robot_msgs.msg import SpeakerSegmentArray, Transcript
from std_msgs.msg import Bool


class AttentionNode(Node):
    """Fusionne wake_event + transcript (+ plus tard vision/regard) pour décider
    si la parole s'adresse au robot. Pour l'instant : heuristique temporelle simple
    (wake word suivi d'une transcription non vide = adressé)."""

    def __init__(self):
        super().__init__('attention_node')

        self.declare_parameter('awaiting_timeout_sec', 15.0)
        self.declare_parameter('min_transcript_confidence', 0.45)
        self.awaiting_timeout_sec = self.get_parameter('awaiting_timeout_sec').value
        self.min_transcript_confidence = self.get_parameter(
            'min_transcript_confidence').value

        self.addressed_pub = self.create_publisher(Bool, '/robot/attention/addressed', 10)

        self.create_subscription(Bool, '/robot/audio/wake_event', self.on_wake_event, 10)
        self.create_subscription(Transcript, '/robot/audio/transcript', self.on_transcript, 10)
        self.create_subscription(
            SpeakerSegmentArray, '/robot/audio/speaker_segments', self.on_speaker_segments, 10
        )

        self.awaiting = False
        self.awaiting_since = 0.0
        self.last_speaker_id = ''

        self.create_timer(1.0, self.on_timeout_check)
        self.get_logger().info('attention_node prêt.')

    def on_wake_event(self, msg):
        if not msg.data:
            return
        self.awaiting = True
        self.awaiting_since = time.monotonic()

    def on_speaker_segments(self, msg):
        if msg.segments:
            self.last_speaker_id = msg.segments[0].speaker_id

    def on_transcript(self, msg):
        if not self.awaiting:
            # transcription reçue sans wake word récent -> conversation ambiante, pas adressée
            return

        self.awaiting = False
        if msg.confidence < self.min_transcript_confidence:
            self.get_logger().info(
                f'Transcription rejetée avant décision '
                f'(confidence={msg.confidence:.2f} < {self.min_transcript_confidence:.2f}): '
                f'"{msg.text}"'
            )
            return

        addressed = Bool(data=True)
        self.addressed_pub.publish(addressed)
        self.get_logger().info(
            f'Adressé au robot (speaker={self.last_speaker_id or "inconnu"}): "{msg.text}"'
        )

    def on_timeout_check(self):
        if self.awaiting and (time.monotonic() - self.awaiting_since) > self.awaiting_timeout_sec:
            self.get_logger().info('Timeout: aucune transcription après wake word.')
            self.awaiting = False


def main(args=None):
    rclpy.init(args=args)
    node = AttentionNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
