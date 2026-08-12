import rclpy
from rclpy.node import Node
from robot_msgs.msg import FaceExpression, Intent

# Intensité transmise à l'avatar de l'interface.
EMOTION_INTENSITY = {
    'neutre': 0.2,
    'content': 0.7,
    'curieux': 0.6,
    'réfléchit': 0.5,
    'surpris': 0.8,
    'triste': 0.6,
}


class ExpressionControllerNode(Node):
    """Traduit l'intention cognitive (émotion en texte) en paramètres d'expression
    simples consommés par l'interface via `/robot/expression/face`."""

    def __init__(self):
        super().__init__('expression_controller_node')

        self.face_pub = self.create_publisher(FaceExpression, '/robot/expression/face', 10)
        self.create_subscription(Intent, '/robot/cognition/intent', self.on_intent, 10)
        self.get_logger().info('expression_controller_node prêt.')

    def on_intent(self, msg):
        emotion = msg.emotion if msg.emotion in EMOTION_INTENSITY else 'neutre'
        intensity = EMOTION_INTENSITY.get(emotion, 0.3)

        face_msg = FaceExpression()
        face_msg.emotion = emotion
        face_msg.intensity = intensity
        self.face_pub.publish(face_msg)
        self.get_logger().info(f'Expression: {emotion} (intensité={intensity})')


def main(args=None):
    rclpy.init(args=args)
    node = ExpressionControllerNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
