import cv2
import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import CompressedImage
from std_msgs.msg import Bool


class VisionNode(Node):
    def __init__(self):
        super().__init__('vision_node')

        self.declare_parameter('camera_index', 0)
        # Le modèle raisonne sur des images clés, pas sur une vidéo brute. Une image
        # compressée par seconde suffit au dialogue visuel et évite ~79 Mio/s de BGR.
        self.declare_parameter('fps', 1.0)
        self.declare_parameter('width', 1280)
        self.declare_parameter('height', 720)
        self.declare_parameter('jpeg_quality', 82)

        self.camera_index = self.get_parameter('camera_index').value
        fps = self.get_parameter('fps').value
        self.width = self.get_parameter('width').value
        self.height = self.get_parameter('height').value
        self.jpeg_quality = self.get_parameter('jpeg_quality').value

        self.publisher = self.create_publisher(
            CompressedImage, '/robot/vision/camera_frame', 2)
        self.status_pub = self.create_publisher(Bool, '/robot/vision/camera_enabled', 10)
        self.create_subscription(
            Bool, '/robot/system/camera_enabled', self.on_camera_enabled, 10)
        power_qos = QoSProfile(
            depth=1,
            durability=DurabilityPolicy.TRANSIENT_LOCAL,
            reliability=ReliabilityPolicy.RELIABLE,
        )
        self.create_subscription(
            Bool, '/robot/system/enabled', self.on_agent_enabled, power_qos)

        self.cap = None
        self.enabled = False
        self.agent_enabled = False
        self.status_pub.publish(Bool(data=False))

        self.timer = self.create_timer(1.0 / fps, self.on_timer)
        self.get_logger().info(
            f'vision_node démarré, caméra désactivée par défaut '
            f'({self.camera_index}, {self.width}x{self.height} @ {fps}fps si activée)')

    def _open_camera(self, required=False):
        cap = cv2.VideoCapture(self.camera_index)
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)

        if not cap.isOpened():
            cap.release()
            self.enabled = False
            self.status_pub.publish(Bool(data=False))
            self.get_logger().error(
                f'Impossible d\'ouvrir la caméra index {self.camera_index}')
            if required:
                raise RuntimeError(f'Camera index {self.camera_index} unavailable')
            return False

        self.cap = cap
        self.enabled = True
        self.status_pub.publish(Bool(data=True))
        return True

    def _close_camera(self):
        if self.cap is not None:
            self.cap.release()
            self.cap = None
        self.enabled = False
        self.status_pub.publish(Bool(data=False))

    def on_camera_enabled(self, msg):
        requested = bool(msg.data) and self.agent_enabled
        if requested == self.enabled:
            self.status_pub.publish(Bool(data=self.enabled))
            return

        if requested:
            if self._open_camera():
                self.get_logger().info('Caméra réactivée ; publication du flux reprise.')
        else:
            self._close_camera()
            self.get_logger().info('Caméra désactivée ; périphérique libéré et flux arrêté.')

    def on_agent_enabled(self, msg):
        self.agent_enabled = bool(msg.data)
        if not self.agent_enabled and (self.enabled or self.cap is not None):
            self._close_camera()
        self.get_logger().info(
            f'Traitement visuel {"autorisé" if self.agent_enabled else "suspendu"}.')

    def on_timer(self):
        if not self.agent_enabled or not self.enabled or self.cap is None:
            return
        ok, frame = self.cap.read()
        if not ok:
            self.get_logger().warning('Frame caméra non lue')
            return

        ok, encoded = cv2.imencode(
            '.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, int(self.jpeg_quality)])
        if not ok:
            self.get_logger().warning('Compression JPEG caméra impossible')
            return

        msg = CompressedImage()
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.header.frame_id = 'camera'
        msg.format = 'jpeg; source=camera'
        msg.data = encoded.tobytes()
        self.publisher.publish(msg)

    def destroy_node(self):
        self._close_camera()
        super().destroy_node()


def main(args=None):
    rclpy.init(args=args)
    node = VisionNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
