import asyncio
import base64
import binascii
import hmac
import json
import os
import threading
from urllib.parse import parse_qs, urlparse

import rclpy
import websockets
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from robot_msgs.msg import FaceExpression, Intent, SchedulerState, Transcript
from robot_msgs.srv import MemoryBrowse, MemoryDelete
from sensor_msgs.msg import CompressedImage
from std_msgs.msg import Bool, Float32, String

PRIORITY_NAMES = ['SAFETY', 'USER_INTERRUPT', 'USER_TASK', 'BACKGROUND']


class UiBridgeNode(Node):
    """Relaie l'état système + les textes (transcript/réponse) vers l'UI web (app
    Next.js, `ui-next/`) via WebSocket, pour visualiser en direct ce que fait le robot
    (écoute, réflexion, réponse) — équivalent d'un HUD façon Jarvis.

    Pur pont WebSocket : ne sert plus de fichiers statiques (l'ancienne UI HTML+JS
    vanille servie ici a été remplacée par l'app Next.js, servie par son propre
    serveur — `npm run dev` ou un build de prod)."""

    def __init__(self):
        super().__init__('ui_bridge_node')

        self.declare_parameter('ws_host', os.environ.get('MIRA_WS_HOST', '127.0.0.1'))
        self.declare_parameter('ws_port', 8765)
        self.declare_parameter('ws_token', os.environ.get('MIRA_WS_TOKEN', ''))
        host = self.get_parameter('ws_host').value
        port = self.get_parameter('ws_port').value
        self.ws_token = str(self.get_parameter('ws_token').value)

        if host not in ('127.0.0.1', '::1', 'localhost') and not self.ws_token:
            raise ValueError(
                'MIRA_WS_TOKEN est obligatoire lorsque le bridge écoute hors de la boucle locale.')

        self.ws_clients = set()
        self.loop = None
        self.camera_enabled = False
        self.screen_share_active = False
        self.agent_enabled = False

        self.create_subscription(String, '/robot/system/state', self.on_state, 10)
        self.create_subscription(Transcript, '/robot/audio/transcript', self.on_transcript, 10)
        self.create_subscription(Intent, '/robot/cognition/intent', self.on_intent, 10)
        self.create_subscription(
            SchedulerState, '/robot/system/scheduler', self.on_scheduler, 10)
        self.create_subscription(FaceExpression, '/robot/expression/face', self.on_face, 10)
        self.create_subscription(Float32, '/robot/speech/level', self.on_level, 10)
        self.create_subscription(Float32, '/robot/speech/viseme', self.on_viseme, 10)
        self.create_subscription(String, '/robot/speech/viseme_shape', self.on_viseme_shape, 10)
        self.create_subscription(String, '/robot/cognition/partial', self.on_partial, 10)
        self.create_subscription(
            Bool, '/robot/vision/camera_enabled', self.on_camera_status, 10)
        power_qos = QoSProfile(
            depth=1,
            durability=DurabilityPolicy.TRANSIENT_LOCAL,
            reliability=ReliabilityPolicy.RELIABLE,
        )
        self.create_subscription(
            Bool, '/robot/system/enabled', self.on_agent_enabled, power_qos)
        self.power_pub = self.create_publisher(Bool, '/robot/system/power', 10)
        self.mute_pub = self.create_publisher(Bool, '/robot/system/mute', 10)
        # Deux coupures indépendantes : le micro (entrée) et la voix (sortie). Elles
        # permettent d'écrire au robot tout en l'entendant répondre, ou de lui parler
        # en lisant sa réponse.
        self.mute_output_pub = self.create_publisher(Bool, '/robot/system/mute_output', 10)
        self.camera_enabled_pub = self.create_publisher(
            Bool, '/robot/system/camera_enabled', 10)
        self.screen_share_active_pub = self.create_publisher(
            Bool, '/robot/system/screen_share_active', 10)
        self.screen_frame_pub = self.create_publisher(
            CompressedImage, '/robot/vision/screen_frame', 2)
        # Chemin d'interruption sans micro : indispensable pour valider la préemption
        # indépendamment de l'acoustique de la pièce.
        self.interrupt_pub = self.create_publisher(String, '/robot/system/interrupt', 10)

        # Panneau « Mémoire » + historique de conversation de l'UI : lecture/suppression
        # directes du vault, pas de recherche sémantique (voir memory_node.py::on_browse).
        self.memory_browse_client = self.create_client(MemoryBrowse, '/robot/memory/browse')
        self.memory_delete_client = self.create_client(MemoryDelete, '/robot/memory/delete')

        self.server_thread = threading.Thread(target=self._run_server, args=(host, port), daemon=True)
        self.server_thread.start()

        self.get_logger().info(f'ui_bridge_node prêt (ws://{host}:{port}).')

    def _run_server(self, host, port):
        asyncio.run(self._serve(host, port))

    async def _serve(self, host, port):
        self.loop = asyncio.get_running_loop()

        async def handler(websocket):
            if not self._authorized(websocket):
                await websocket.close(code=1008, reason='Jeton WebSocket invalide')
                return
            self.ws_clients.add(websocket)
            self.get_logger().info(f'UI connectée ({len(self.ws_clients)} client(s)).')
            try:
                await websocket.send(json.dumps({
                    'type': 'camera', 'enabled': self.camera_enabled}))
                await websocket.send(json.dumps({
                    'type': 'screen_share', 'active': self.screen_share_active}))
                await websocket.send(json.dumps({
                    'type': 'power', 'enabled': self.agent_enabled}))
                async for raw in websocket:
                    self._handle_client_message(raw)
            finally:
                self.ws_clients.discard(websocket)
                if not self.ws_clients and self.screen_share_active:
                    self.screen_share_active = False
                    self.screen_share_active_pub.publish(Bool(data=False))

        # Une capture JPEG est plafonnée côté UI à 1600 px, mais peut dépasser la
        # limite WebSocket par défaut de 1 Mio sur un écran très détaillé.
        async with websockets.serve(handler, host, port, max_size=8 * 1024 * 1024):
            await asyncio.Future()  # tourne indéfiniment

    def _authorized(self, websocket):
        if not self.ws_token:
            return True
        request = getattr(websocket, 'request', None)
        path = getattr(request, 'path', '') or getattr(websocket, 'path', '')
        supplied = parse_qs(urlparse(path).query).get('token', [''])[0]
        return hmac.compare_digest(self.ws_token, supplied)

    def _handle_client_message(self, raw):
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            return
        kind = msg.get('type')
        if kind == 'power':
            enabled = bool(msg.get('enabled', False))
            self.power_pub.publish(Bool(data=enabled))
            self.get_logger().info(
                f'Demande UI : {"démarrer" if enabled else "arrêter"} l’agent.')
        elif kind == 'mute' and self.agent_enabled:
            muted = bool(msg.get('muted', False))
            self.mute_pub.publish(Bool(data=muted))
            self.get_logger().info(f'Mute défini à {muted} (via UI).')
            self._broadcast({'type': 'mute', 'muted': muted})
        elif kind == 'mute_output' and self.agent_enabled:
            muted = bool(msg.get('muted', False))
            self.mute_output_pub.publish(Bool(data=muted))
            self.get_logger().info(f'Sortie audio muette = {muted} (via UI).')
            self._broadcast({'type': 'mute_output', 'muted': muted})
        elif kind == 'camera' and self.agent_enabled:
            enabled = bool(msg.get('enabled', False))
            self.camera_enabled = enabled
            self.camera_enabled_pub.publish(Bool(data=enabled))
            self.get_logger().info(
                f'Caméra {"activée" if enabled else "désactivée"} (via UI).')
            self._broadcast({'type': 'camera', 'enabled': enabled})
        elif kind == 'screen_share' and self.agent_enabled:
            active = bool(msg.get('active', False))
            self.screen_share_active = active
            self.screen_share_active_pub.publish(Bool(data=active))
            self.get_logger().info(
                f'Partage d\'écran {"actif" if active else "arrêté"} (via UI).')
            self._broadcast({'type': 'screen_share', 'active': active})
        elif kind == 'visual_frame' and self.agent_enabled:
            self._publish_visual_frame(msg)
        elif kind == 'interrupt' and self.agent_enabled:
            text = str(msg.get('text', '')).strip()
            self.interrupt_pub.publish(String(data=text))
            self.get_logger().info(
                f'Interruption via UI : {repr(text) if text else "arrêt sec"}.')
            # Renvoyé à TOUS les clients : une instruction tapée ne passe pas par le
            # micro, donc aucun `transcript` n'est publié — sans cet écho, le message
            # de l'utilisateur n'apparaîtrait nulle part dans le fil de discussion.
            if text:
                self._broadcast({'type': 'user_text', 'text': text})
        elif kind == 'memory_browse':
            self._memory_browse(str(msg.get('kind', '')), int(msg.get('limit', 20) or 20))
        elif kind == 'memory_delete':
            name = str(msg.get('name', '')).strip()
            if name:
                self._memory_delete(name)

    def _publish_visual_frame(self, payload):
        """Valide une capture navigateur et la publie comme image ROS compressée.

        Le JSON reste le canal de contrôle existant ; seules des images JPEG bornées
        sont acceptées afin qu'un client ne puisse pas injecter un message arbitraire
        ou saturer accidentellement le graphe ROS.
        """
        if payload.get('source') != 'screen' or payload.get('mime') != 'image/jpeg':
            return
        encoded = payload.get('data', '')
        if not isinstance(encoded, str) or len(encoded) > 8 * 1024 * 1024:
            self.get_logger().warning('Capture écran ignorée : taille invalide.')
            return
        try:
            image = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            self.get_logger().warning('Capture écran ignorée : base64 invalide.')
            return
        if not image.startswith(b'\xff\xd8') or len(image) > 6 * 1024 * 1024:
            self.get_logger().warning('Capture écran ignorée : JPEG invalide ou trop grand.')
            return

        capture = 'region' if payload.get('capture') == 'region' else 'surface'
        frame = CompressedImage()
        frame.header.stamp = self.get_clock().now().to_msg()
        frame.header.frame_id = 'screen'
        frame.format = f'jpeg; source=screen; capture={capture}'
        frame.data = image
        self.screen_frame_pub.publish(frame)

    def _memory_browse(self, kind, limit):
        # L'UI déjà ouverte se reconnecte parfois quelques millisecondes avant que
        # memory_node ait fini son initialisation. Attendre brièvement évite de perdre
        # la toute première demande et de laisser le panneau bloqué sur « Chargement ».
        if (
            not self.memory_browse_client.service_is_ready()
            and not self.memory_browse_client.wait_for_service(timeout_sec=2.0)
        ):
            self.get_logger().warning('memory_browse: service /robot/memory/browse indisponible.')
            return
        request = MemoryBrowse.Request()
        request.kind = kind
        request.limit = limit
        future = self.memory_browse_client.call_async(request)
        future.add_done_callback(lambda f, k=kind: self._on_memory_browse(f, k))

    def _on_memory_browse(self, future, kind):
        try:
            result = future.result()
        except Exception as exc:
            self.get_logger().error(f'memory_browse a échoué: {exc}')
            return
        items = [
            {'name': n, 'kind': k, 'text': t, 'date': d}
            for n, k, t, d in zip(result.names, result.kinds, result.texts, result.dates)
        ]
        self._broadcast({'type': 'memory_browse_result', 'kind': kind or 'faits', 'items': items})

    def _memory_delete(self, name):
        if (
            not self.memory_delete_client.service_is_ready()
            and not self.memory_delete_client.wait_for_service(timeout_sec=2.0)
        ):
            self.get_logger().warning('memory_delete: service /robot/memory/delete indisponible.')
            return
        request = MemoryDelete.Request()
        request.name = name
        future = self.memory_delete_client.call_async(request)
        future.add_done_callback(lambda f, n=name: self._on_memory_delete(f, n))

    def _on_memory_delete(self, future, name):
        try:
            result = future.result()
        except Exception as exc:
            self.get_logger().error(f'memory_delete a échoué: {exc}')
            return
        self._broadcast({'type': 'memory_delete_result', 'name': name, 'ok': result.ok})

    def _broadcast(self, payload: dict):
        if self.loop is None or not self.ws_clients:
            return
        data = json.dumps(payload)

        async def _send():
            dead = set()
            for ws in list(self.ws_clients):
                try:
                    await ws.send(data)
                except Exception:
                    dead.add(ws)
            self.ws_clients.difference_update(dead)

        asyncio.run_coroutine_threadsafe(_send(), self.loop)

    def on_state(self, msg):
        self._broadcast({
            'type': 'state',
            'state': msg.data if self.agent_enabled else 'stopped',
        })

    def on_transcript(self, msg):
        if not self.agent_enabled:
            return
        self._broadcast({'type': 'transcript', 'text': msg.text})

    def on_intent(self, msg):
        if not self.agent_enabled:
            return
        tools = [
            {'name': name, 'label': label, 'summary': summary}
            for name, label, summary in zip(
                msg.tool_names, msg.tool_labels, msg.tool_summaries)
        ]
        self._broadcast({
            'type': 'intent',
            'text': msg.response_text,
            'emotion': msg.emotion,
            'tools': tools,
        })

    def on_face(self, msg):
        if not self.agent_enabled:
            return
        self._broadcast({'type': 'face', 'emotion': msg.emotion, 'intensity': msg.intensity})

    def on_level(self, msg):
        if not self.agent_enabled:
            return
        self._broadcast({'type': 'level', 'v': msg.data})

    def on_viseme(self, msg):
        if not self.agent_enabled:
            return
        self._broadcast({'type': 'viseme', 'v': msg.data})

    def on_viseme_shape(self, msg):
        if not self.agent_enabled:
            return
        self._broadcast({'type': 'viseme_shape', 'v': msg.data})

    def on_partial(self, msg):
        """Réponse en cours de génération (streaming), avant l'Intent final."""
        if not self.agent_enabled:
            return
        self._broadcast({'type': 'partial', 'text': msg.data})

    def on_camera_status(self, msg):
        """Retour autoritatif de vision_node après ouverture/libération du device."""
        self.camera_enabled = self.agent_enabled and bool(msg.data)
        self._broadcast({'type': 'camera', 'enabled': self.camera_enabled})

    def on_agent_enabled(self, msg):
        """Applique l'état autoritatif et neutralise les capteurs à l'arrêt."""
        self.agent_enabled = bool(msg.data)
        muted = not self.agent_enabled
        self.mute_pub.publish(Bool(data=muted))
        self.mute_output_pub.publish(Bool(data=muted))
        self._broadcast({'type': 'mute', 'muted': muted})
        self._broadcast({'type': 'mute_output', 'muted': muted})

        if not self.agent_enabled:
            self.camera_enabled = False
            self.screen_share_active = False
            self.camera_enabled_pub.publish(Bool(data=False))
            self.screen_share_active_pub.publish(Bool(data=False))
            self._broadcast({'type': 'camera', 'enabled': False})
            self._broadcast({'type': 'screen_share', 'active': False})

        self._broadcast({'type': 'power', 'enabled': self.agent_enabled})
        self._broadcast({
            'type': 'state',
            'state': 'idle' if self.agent_enabled else 'stopped',
        })

    def on_scheduler(self, msg):
        def item(task):
            return {
                'id': task.task_id,
                'priority': PRIORITY_NAMES[task.priority]
                if task.priority < len(PRIORITY_NAMES) else str(task.priority),
                'state': task.state,
                'text': task.text,
            }

        self._broadcast({
            'type': 'scheduler',
            'active': None if msg.idle else item(msg.active),
            'queue': [item(t) for t in msg.queue],
        })


def main(args=None):
    rclpy.init(args=args)
    node = UiBridgeNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
