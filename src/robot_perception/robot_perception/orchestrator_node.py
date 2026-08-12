import heapq
import itertools
import queue
import re
import threading
import time
from dataclasses import dataclass, field

import rclpy
from rclpy.action import ActionClient
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from robot_msgs.action import Generate, Speak
from robot_msgs.msg import SchedulerState, TaskStatus, Transcript
from std_msgs.msg import Bool, String

from robot_perception import interrupt_policy

PRIORITY_NAMES = {
    TaskStatus.PRIORITY_SAFETY: 'SAFETY',
    TaskStatus.PRIORITY_USER_INTERRUPT: 'USER_INTERRUPT',
    TaskStatus.PRIORITY_USER_TASK: 'USER_TASK',
    TaskStatus.PRIORITY_BACKGROUND: 'BACKGROUND',
}

SPEECH_SENTENCE_BOUNDARY = re.compile(r'(?<=[.!?…])(?:\s+|$)')


def ready_speech_segments(text, consumed=0):
    """Extrait uniquement les phrases terminées d'un texte LLM encore incomplet.

    `consumed` est un index dans le texte cumulatif reçu au callback précédent. Les
    espaces qui suivent une ponctuation sont consommés avec elle, ce qui évite de
    réémettre une phrase lorsque le fragment suivant arrive.
    """
    text = text or ''
    cursor = max(0, min(int(consumed), len(text)))
    segments = []
    for match in SPEECH_SENTENCE_BOUNDARY.finditer(text):
        if match.end() <= cursor:
            continue
        segment = text[cursor:match.end()].strip()
        cursor = match.end()
        if segment:
            segments.append(segment)
    return segments, cursor


@dataclass
class Task:
    task_id: str
    priority: int
    text: str
    speaker_id: str = ''
    kind: str = 'dialogue'
    state: str = 'queued'
    prior_text: str = ''
    prior_spoken: str = ''
    cancelled: bool = field(default=False, compare=False)


class IncrementalSpeech:
    """Transforme le feedback texte du LLM en goals TTS séquentiels.

    Chaque goal intermédiaire inhibe la période de grâce micro. Une seule période est
    publiée par l'orchestrateur quand toute la réponse finale a été prononcée.
    """

    def __init__(self, owner, task):
        self.owner = owner
        self.task = task
        self.items = queue.Queue()
        self.lock = threading.Lock()
        self.source = ''
        self.consumed = 0
        self.tool_active = False
        self.finalized = False
        self.stopped = False
        self.spoken_parts = []
        self.completed = True
        self.emotion = 'neutre'
        self.created_at = time.monotonic()
        self.first_segment_logged = False
        self.worker = threading.Thread(target=self._run, daemon=True)
        self.worker.start()

    def on_generate_feedback(self, wrapped):
        feedback = wrapped.feedback
        if feedback.stage == 'tool':
            self._on_tool_stage()
            return
        if feedback.stage != 'streaming':
            return

        with self.lock:
            if self.stopped or self.finalized:
                return
            if self.tool_active:
                # Le texte après un outil est une nouvelle génération, repartant de 0.
                self.source = ''
                self.consumed = 0
                self.tool_active = False
            partial = feedback.partial_text or ''
            if self.source and not partial.startswith(self.source):
                self.owner.get_logger().warning(
                    'Fragment LLM non cumulatif : streaming vocal suspendu pour ce tour.')
                return
            self.source = partial
            segments, self.consumed = ready_speech_segments(
                partial, self.consumed)

        for segment in segments:
            self._enqueue(segment)

    def _on_tool_stage(self):
        with self.lock:
            self.tool_active = True
            self.source = ''
            self.consumed = 0
            # Les segments pas encore pris par le worker appartiennent au brouillon
            # précédant l'outil et ne doivent jamais être prononcés.
            while True:
                try:
                    self.items.get_nowait()
                except queue.Empty:
                    break
            if self.owner.speak_handle is not None:
                self.owner.get_logger().warning(
                    'Un appel d’outil est arrivé après le début de la parole ; '
                    'le segment actif sera terminé avant la réponse outillée.')

    def _enqueue(self, text):
        text = (text or '').strip()
        if not text:
            return
        with self.lock:
            if self.stopped:
                return
            if not self.first_segment_logged:
                self.first_segment_logged = True
                self.owner.get_logger().info(
                    'Streaming vocal : première phrase prête après '
                    f'{time.monotonic() - self.created_at:.2f}s.')
        self.items.put(text)
        with self.owner.lock:
            if self.owner.active is self.task and not self.task.cancelled:
                self.task.state = 'speaking'
        self.owner._publish_scheduler()

    def finish(self, final_text, emotion='neutre'):
        final_text = (final_text or '').strip()
        with self.lock:
            if self.stopped or self.finalized:
                return
            self.finalized = True
            self.emotion = emotion or 'neutre'
            prefix = self.source[:self.consumed]
            if prefix and final_text.startswith(prefix):
                remaining = final_text[len(prefix):].strip()
            elif self.consumed == 0:
                remaining = final_text
            else:
                # Le flux Ollama est normalement strictement cumulatif. Ce repli évite
                # de répéter toute la réponse si un futur modèle réécrit son préfixe.
                remaining = final_text[self.consumed:].strip()
                self.owner.get_logger().warning(
                    'Réponse finale différente du préfixe déjà prononcé.')
        if remaining:
            self.items.put(remaining)
        self.items.put(None)

    def abort(self):
        with self.lock:
            if self.stopped:
                return
            self.stopped = True
        self.items.put(None)

    def wait(self):
        # Aucune limite totale : une longue réponse peut contenir autant de segments
        # que nécessaire. Chaque action interne possède déjà son timeout d'inactivité.
        while self.worker.is_alive():
            self.worker.join(timeout=0.5)
        with self.lock:
            spoken = ' '.join(part for part in self.spoken_parts if part).strip()
        return spoken, self.completed

    def _feedback(self, wrapped):
        current = wrapped.feedback.spoken_text
        with self.lock:
            prefix = ' '.join(self.spoken_parts).strip()
        self.owner._last_feedback_spoken = ' '.join(
            part for part in (prefix, current) if part).strip()

    def _run(self):
        while True:
            text = self.items.get()
            if text is None or self.task.cancelled:
                return

            goal = Speak.Goal()
            goal.text = text
            goal.emotion = self.emotion
            goal.suppress_grace = True
            result = self.owner._send_and_wait(
                self.owner.speak_client, goal, self.task, 'speak_handle',
                feedback_cb=self._feedback)
            spoken = result.spoken_text if result is not None else ''
            with self.lock:
                if spoken:
                    self.spoken_parts.append(spoken)
                all_spoken = ' '.join(self.spoken_parts).strip()
            self.owner._last_feedback_spoken = all_spoken

            if result is None or not result.completed:
                self.completed = False
                return
            with self.lock:
                finalized = self.finalized
            if not finalized:
                # Pocket a fini la phrase disponible mais le LLM écrit encore la suite.
                self.owner.state_pub.publish(String(data='thinking'))


class OrchestratorNode(Node):
    """Cœur de l'OS : un ordonnanceur à priorités, plus un client des Actions
    `/robot/cognition/generate` et `/robot/speech/speak`.

    Il ne contient plus de LLM conversationnel (parti dans `cognition_node`) : sa seule
    responsabilité est de décider *quoi* tourne maintenant, *quoi* attend, et *quoi*
    doit être coupé — le rôle d'un noyau, pas d'un cerveau."""

    def __init__(self):
        super().__init__('orchestrator_node')

        self.declare_parameter('transcript_max_age_sec', 3.0)
        self.declare_parameter('action_wait_timeout_sec', 120.0)
        self.declare_parameter('adapt_window_sec', 12.0)
        self.declare_parameter('barge_in_context_sec', 15.0)
        self.declare_parameter('incremental_tts_enabled', True)
        self.declare_parameter('start_enabled', False)
        self.declare_parameter(
            'start_greeting', 'Bonjour, je suis prête. Comment puis-je vous aider ?')

        self.transcript_max_age_sec = self.get_parameter('transcript_max_age_sec').value
        self.action_wait_timeout_sec = self.get_parameter('action_wait_timeout_sec').value
        self.adapt_window_sec = self.get_parameter('adapt_window_sec').value
        self.barge_in_context_sec = self.get_parameter('barge_in_context_sec').value
        self.incremental_tts_enabled = bool(
            self.get_parameter('incremental_tts_enabled').value)
        self.enabled = bool(self.get_parameter('start_enabled').value)
        self.start_greeting = str(self.get_parameter('start_greeting').value).strip()

        group = ReentrantCallbackGroup()
        self.generate_client = ActionClient(
            self, Generate, '/robot/cognition/generate', callback_group=group)
        self.speak_client = ActionClient(
            self, Speak, '/robot/speech/speak', callback_group=group)

        self.state_pub = self.create_publisher(String, '/robot/system/state', 10)
        self.spoken_pub = self.create_publisher(String, '/robot/speech/spoken', 10)
        self.grace_pub = self.create_publisher(
            Bool, '/robot/conversation/grace_period', 10)
        self.scheduler_pub = self.create_publisher(SchedulerState, '/robot/system/scheduler', 10)
        power_qos = QoSProfile(
            depth=1,
            durability=DurabilityPolicy.TRANSIENT_LOCAL,
            reliability=ReliabilityPolicy.RELIABLE,
        )
        self.enabled_pub = self.create_publisher(
            Bool, '/robot/system/enabled', power_qos)
        self.input_mute_pub = self.create_publisher(Bool, '/robot/system/mute', 10)
        self.output_mute_pub = self.create_publisher(
            Bool, '/robot/system/mute_output', 10)

        self.create_subscription(Transcript, '/robot/audio/transcript', self.on_transcript, 10)
        self.create_subscription(Bool, '/robot/attention/addressed', self.on_addressed, 10)
        # Barge-in en deux temps : le wake word ouvre l'écoute, mais ne coupe jamais
        # la voix à lui seul. Le texte transcrit passe ensuite par `_admit`, qui décide
        # entre arrêt déterministe, adaptation avec préemption et mise en file. Cela
        # empêche un faux positif acoustique de couper le TTS sans instruction valide.
        self.create_subscription(Bool, '/robot/audio/wake_event', self.on_wake_event, 10)
        # Chemin d'interruption hors micro (bouton de l'UI, ligne de commande) : il
        # rend la préemption testable sans dépendre de l'acoustique.
        self.create_subscription(String, '/robot/system/interrupt', self.on_interrupt, 10)
        self.create_subscription(
            Bool, '/robot/system/power', self.on_power, 10)

        self.last_transcript_text = ''
        self.last_transcript_ts = 0.0
        self.last_speaker_id = ''
        # Dernière tâche coupée : le contexte d'adaptation doit survivre à la mort de
        # la tâche, car en barge-in acoustique la voix est coupée plusieurs secondes
        # avant que la phrase de l'utilisateur soit transcrite.
        self.last_cut = None
        # Contexte capturé au wake word, avant le STT. Il permet encore de classer le
        # texte si la réponse se termine naturellement pendant la transcription.
        self.pending_barge_in = None

        self.lock = threading.Condition()
        self.submit_lock = threading.Lock()  # sérialise les décisions d'admission
        self._last_feedback_spoken = ''
        self.queue = []                     # tas de (priorité, séquence, Task)
        self.counter = itertools.count()
        self.active = None                  # Task en cours
        self.generate_handle = None         # goal handle en cours, pour l'annuler
        self.speak_handle = None
        self.shutdown = False

        self.worker = threading.Thread(target=self._run_scheduler, daemon=True)
        self.worker.start()

        self.enabled_pub.publish(Bool(data=self.enabled))
        self.input_mute_pub.publish(Bool(data=not self.enabled))
        self.output_mute_pub.publish(Bool(data=not self.enabled))
        self.state_pub.publish(String(data='idle' if self.enabled else 'stopped'))

        self.get_logger().info(
            'orchestrator_node prêt (ordonnanceur à priorités, routeur acoustique, '
            f'agent {"démarré" if self.enabled else "arrêté"}).')

    # ------------------------------------------------------------------ entrées

    def on_power(self, msg):
        """Active ou suspend l'agent sans arrêter aucun nœud ROS.

        À l'arrêt, toutes les tâches sont annulées et les entrées sont neutralisées.
        Au démarrage, le micro et la voix sont réactivés puis une salutation locale
        est envoyée directement au TTS, sans solliciter le LLM ni la mémoire.
        """
        requested = bool(msg.data)
        with self.lock:
            changed = requested != self.enabled
            self.enabled = requested
            self.last_transcript_text = ''
            self.last_transcript_ts = 0.0
            self.last_speaker_id = ''
            self.pending_barge_in = None
            self.last_cut = None

        # Publier l'autorisation avant toute salutation laisse aux nœuds audio,
        # transcription, cognition et vision le temps de sortir du mode suspendu.
        self.enabled_pub.publish(Bool(data=requested))

        if not requested:
            self._request_stop('mise à l’arrêt de l’agent')
            self.input_mute_pub.publish(Bool(data=True))
            self.output_mute_pub.publish(Bool(data=True))
            self.state_pub.publish(String(data='stopped'))
        else:
            self.input_mute_pub.publish(Bool(data=False))
            self.output_mute_pub.publish(Bool(data=False))
            self.state_pub.publish(String(data='idle'))
            if changed and self.start_greeting:
                timer = threading.Timer(0.25, self._queue_start_greeting)
                timer.daemon = True
                timer.start()

        self._publish_scheduler()
        self.get_logger().info(
            f'Agent {"démarré" if requested else "arrêté"} (nœuds ROS maintenus).')

    def _queue_start_greeting(self):
        if not self.enabled or not self.start_greeting:
            return
        self._enqueue(Task(
            task_id=f't{next(self.counter)}',
            priority=TaskStatus.PRIORITY_USER_INTERRUPT,
            text=self.start_greeting,
            speaker_id='system',
            kind='greeting',
        ))

    def on_transcript(self, msg):
        if not self.enabled:
            return
        self.last_transcript_text = msg.text
        self.last_transcript_ts = time.monotonic()
        self.last_speaker_id = msg.speaker_id

    def on_addressed(self, msg):
        if not self.enabled or not msg.data:
            return
        age = time.monotonic() - self.last_transcript_ts
        if age > self.transcript_max_age_sec:
            self.get_logger().warning(f'Transcript trop ancien ({age:.1f}s), ignoré.')
            return
        self.submit(self.last_transcript_text, self.last_speaker_id)

    def on_wake_event(self, msg):
        if not self.enabled or not msg.data:
            return
        with self.lock:
            active = self.active
            speaking = active is not None and active.state == 'speaking'
            if speaking:
                self.pending_barge_in = {
                    'text': active.text,
                    'spoken': self._last_feedback_spoken,
                    'ts': time.monotonic(),
                }
        if speaking:
            self.get_logger().info(
                'Wake word pendant la parole : transcription avant décision, '
                'TTS maintenu.'
            )

    def on_interrupt(self, msg):
        """Un message vide = arrêt sec. Sinon, la phrase est traitée comme une parole
        adressée au robot, en court-circuitant le micro."""
        if not self.enabled:
            return
        text = msg.data.strip()
        if not text:
            self._request_stop('interruption manuelle')
            return
        self.submit(text, 'ui')

    # ------------------------------------------------------------------ décision

    def submit(self, text, speaker_id):
        """Admission d'une nouvelle parole. Déportée dans un thread : la classification
        peut prendre une seconde, et les callbacks ROS ne doivent jamais bloquer —
        c'est par eux qu'arriveraient les instructions suivantes."""
        text = (text or '').strip()
        if not self.enabled or not text:
            return
        threading.Thread(target=self._submit, args=(text, speaker_id), daemon=True).start()

    def _submit(self, text, speaker_id):
        with self.submit_lock:
            if not self.enabled:
                return
            self._admit(text, speaker_id)

    def _admit(self, text, speaker_id):
        if not self.enabled:
            return
        # 1. Ordre d'arrêt : chemin déterministe, jamais soumis au LLM.
        if interrupt_policy.is_stop(text):
            self._request_stop(f'ordre d\'arrêt : "{text}"')
            return

        with self.lock:
            active = self.active
            busy = active is not None
            pending = None
            # Une instruction UI est déjà du texte fiable et ne doit jamais consommer
            # le contexte d'un faux wake word acoustique resté en attente.
            if speaker_id != 'ui' and self.pending_barge_in is not None:
                age = time.monotonic() - self.pending_barge_in['ts']
                if age <= self.barge_in_context_sec:
                    pending = self.pending_barge_in
                self.pending_barge_in = None

        if not busy and pending is None:
            task = self._task_after_cut(text, speaker_id)
            if task is not None:
                self._enqueue(task)
            return

        # 2. Sinon : est-ce une correction, une nouvelle demande, ou simplement une
        # transcription incohérente due au bruit / à l'écho du robot ?
        context_text = active.text if busy else pending['text']
        context_spoken = self._spoken_so_far() if busy else pending['spoken']
        route = self._route(context_text, text, context_spoken)
        if route == 'ignore':
            self.get_logger().info(
                f'Transcription IGNORÉE (bruit ou parole non exploitable) : "{text}"')
            return

        if route == 'related':
            # `prior_spoken` = ce que l'utilisateur a réellement entendu. Si la tâche
            # active n'a pas encore ouvert la bouche, on transmet ce que la tâche
            # qu'elle avait elle-même interrompue avait eu le temps de dire.
            if busy:
                spoken = (
                    active.prior_spoken
                    if active.state == 'generating'
                    else self._spoken_so_far()
                )
            else:
                spoken = pending['spoken']
            self.get_logger().info(f'Instruction LIÉE -> adaptation immédiate : "{text}"')
            task = Task(
                task_id=f't{next(self.counter)}',
                priority=TaskStatus.PRIORITY_USER_INTERRUPT,
                text=text, speaker_id=speaker_id,
                prior_text=context_text, prior_spoken=spoken)
            self._enqueue(task)
            if busy:
                self._cancel_active('adaptation')
        else:
            self.get_logger().info(f'Instruction INDÉPENDANTE -> mise en file : "{text}"')
            self._enqueue(Task(
                task_id=f't{next(self.counter)}',
                priority=TaskStatus.PRIORITY_USER_TASK,
                text=text, speaker_id=speaker_id))

    def _task_after_cut(self, text, speaker_id):
        """Rien ne tourne — mais si le robot vient d'être coupé, cette phrase est très
        probablement la suite de ce qu'on l'empêchait de dire. On lui rend le contexte."""
        task = Task(
            task_id=f't{next(self.counter)}',
            priority=TaskStatus.PRIORITY_USER_TASK,
            text=text, speaker_id=speaker_id)

        cut = self.last_cut
        if cut is None or (time.monotonic() - cut['ts']) > self.adapt_window_sec:
            return task

        self.last_cut = None
        route = self._route(cut['text'], text, cut['spoken'])
        if route == 'ignore':
            self.get_logger().info(
                f'Transcription IGNORÉE après une coupure : "{text}"')
            return None
        if route == 'related':
            task.prior_text = cut['text']
            task.prior_spoken = cut['spoken']
            self.get_logger().info('Suite d\'une réponse coupée -> contexte réinjecté.')
        return task

    def _route(self, current, new, spoken=''):
        """Adaptation, file ou bruit ; décision locale sans attente réseau/LLM."""
        t0 = time.monotonic()
        route = interrupt_policy.route(None, '', current, new, spoken)
        self.get_logger().info(
            f'Routage en {1000 * (time.monotonic() - t0):.1f} ms -> {route}')
        return route

    # ------------------------------------------------------------------ préemption

    def _request_stop(self, reason):
        """SAFETY : couper la parole et vider la file. Un utilisateur qui dit « stop »
        ne veut pas voir la réponse suivante démarrer dans la foulée."""
        self.get_logger().info(f'ARRÊT ({reason}).')
        with self.lock:
            dropped = len(self.queue)
            self.queue.clear()
            self.pending_barge_in = None
        if dropped:
            self.get_logger().info(f'{dropped} tâche(s) en file abandonnée(s).')
        self._cancel_active('arrêt')
        self._publish_scheduler()

    def _cancel_active(self, reason):
        with self.lock:
            active = self.active
            generate_handle = self.generate_handle
            speak_handle = self.speak_handle
            if active is not None:
                active.cancelled = True
                active.state = 'preempted'
            self.lock.notify_all()

        if active is None:
            return
        self.get_logger().info(f'Préemption de {active.task_id} ({reason}).')
        for handle in (speak_handle, generate_handle):
            if handle is not None:
                try:
                    handle.cancel_goal_async()
                except Exception as exc:
                    self.get_logger().warning(f'Annulation impossible: {exc}')

    def _spoken_so_far(self):
        return getattr(self, '_last_feedback_spoken', '')

    # ------------------------------------------------------------------ boucle

    def _enqueue(self, task):
        with self.lock:
            if not self.enabled:
                self.get_logger().info(
                    f'Tâche {task.task_id} ignorée : agent arrêté.')
                return False
            heapq.heappush(self.queue, (task.priority, next(self.counter), task))
            self.lock.notify_all()
        self._publish_scheduler()
        return True

    def _run_scheduler(self):
        while not self.shutdown:
            with self.lock:
                while not self.queue and not self.shutdown:
                    self.lock.wait(0.5)
                if self.shutdown:
                    return
                _, _, task = heapq.heappop(self.queue)
                task.state = 'generating'
                self.active = task
            self._publish_scheduler()

            try:
                self._run_task(task)
            except Exception as exc:
                self.get_logger().error(f'Erreur sur {task.task_id}: {exc}')
            finally:
                with self.lock:
                    self.active = None
                    self.generate_handle = None
                    self.speak_handle = None
                self._publish_scheduler()
                with self.lock:
                    idle = not self.queue
                if idle:
                    self.state_pub.publish(String(
                        data='idle' if self.enabled else 'stopped'))

    def _run_task(self, task):
        if not self.enabled or task.cancelled:
            return
        if task.kind == 'greeting':
            self._run_greeting(task)
            return

        self.get_logger().info(
            f'▶ {task.task_id} [{PRIORITY_NAMES.get(task.priority, "?")}] "{task.text}"')
        self._last_feedback_spoken = ''

        goal = Generate.Goal()
        goal.text = task.text
        goal.speaker_id = task.speaker_id
        goal.prior_text = task.prior_text
        goal.prior_spoken = task.prior_spoken

        speech_stream = (
            IncrementalSpeech(self, task) if self.incremental_tts_enabled else None)
        generate_result = self._send_and_wait(
            self.generate_client, goal, task, 'generate_handle',
            feedback_cb=(speech_stream.on_generate_feedback if speech_stream else None))
        if generate_result is None or not generate_result.completed or task.cancelled:
            streamed_spoken = ''
            if speech_stream is not None:
                speech_stream.abort()
                streamed_spoken, _ = speech_stream.wait()
            self.get_logger().info(f'✕ {task.task_id} : génération abandonnée.')
            self._record_cut(task, streamed_spoken or task.prior_spoken)
            return

        response_text = generate_result.intent.response_text
        if not response_text:
            return

        with self.lock:
            task.state = 'speaking'
        self._publish_scheduler()

        if speech_stream is not None:
            speech_stream.finish(response_text, generate_result.intent.emotion)
            spoken, completed = speech_stream.wait()
            self.spoken_pub.publish(String(data=spoken or ''))
            if task.cancelled or not completed:
                self._record_cut(task, spoken)
            else:
                # Tous les segments avaient `suppress_grace=True` : une seule fenêtre
                # d'écoute est ouverte après la réponse entière, jamais entre phrases.
                self.grace_pub.publish(Bool(data=True))
            with self.lock:
                task.state = 'done'
            return

        speak_goal = Speak.Goal()
        # Le texte enrichi reste interne au pipeline vocal. L'UI reçoit seulement
        # `response_text`, publié par cognition_node/ui_bridge_node.
        speak_goal.text = generate_result.intent.speech_markup or response_text
        speak_goal.emotion = generate_result.intent.emotion
        speak_goal.suppress_grace = False
        speak_result = self._send_and_wait(
            self.speak_client, speak_goal, task, 'speak_handle',
            feedback_cb=self._on_speak_feedback)

        # Toujours rapporter ce qui a été prononcé, même (surtout) après une coupure :
        # c'est ce qui empêche le modèle de croire qu'il a fini sa phrase.
        spoken = speak_result.spoken_text if speak_result is not None else self._last_feedback_spoken
        self.spoken_pub.publish(String(data=spoken or ''))
        if task.cancelled or (speak_result is not None and not speak_result.completed):
            self._record_cut(task, spoken)
        with self.lock:
            task.state = 'done'

    def _run_greeting(self, task):
        """Prononce la salutation de démarrage sans créer de faux tour utilisateur."""
        self.get_logger().info(f'▶ {task.task_id} [GREETING] "{task.text}"')
        with self.lock:
            task.state = 'speaking'
        self._publish_scheduler()

        goal = Speak.Goal()
        goal.text = task.text
        goal.emotion = 'content'
        goal.suppress_grace = False
        result = self._send_and_wait(
            self.speak_client, goal, task, 'speak_handle',
            feedback_cb=self._on_speak_feedback)
        spoken = result.spoken_text if result is not None else self._last_feedback_spoken
        self.spoken_pub.publish(String(data=spoken or ''))
        with self.lock:
            task.state = 'done'
        if result is None or not result.completed:
            self.get_logger().warning('Salutation de démarrage non prononcée entièrement.')

    def _record_cut(self, task, spoken):
        if not self.enabled or task.kind == 'greeting':
            return
        self.last_cut = {'text': task.text, 'spoken': spoken or '', 'ts': time.monotonic()}

    def _on_speak_feedback(self, feedback):
        self._last_feedback_spoken = feedback.feedback.spoken_text

    def _send_and_wait(self, client, goal, task, handle_attr, feedback_cb=None):
        """Envoie un goal et attend son résultat sans bloquer l'exécuteur.

        Volontairement écrit à la main plutôt qu'avec `send_goal()` synchrone : celui-ci
        interdit d'être réveillé par une préemption pendant l'attente."""
        if not client.wait_for_server(timeout_sec=5.0):
            self.get_logger().error(f'Serveur d\'action indisponible pour {task.task_id}.')
            return None

        # Le délai est un timeout d'INACTIVITÉ, pas une durée maximale de réponse.
        # Chaque feedback LLM/TTS repousse l'échéance, ce qui autorise un nombre
        # quelconque de blocs tout en détectant un composant réellement figé.
        last_progress = [time.monotonic()]

        def tracked_feedback(wrapped):
            last_progress[0] = time.monotonic()
            if feedback_cb is not None:
                try:
                    feedback_cb(wrapped)
                except Exception as exc:
                    self.get_logger().warning(
                        f'Erreur callback de progression : {exc}')

        send_future = client.send_goal_async(
            goal, feedback_callback=tracked_feedback)
        handle = self._wait_future(send_future, timeout=10.0)
        if handle is None or not handle.accepted:
            self.get_logger().error(f'Goal refusé pour {task.task_id}.')
            return None

        with self.lock:
            setattr(self, handle_attr, handle)
            # Préemption arrivée entre l'envoi et l'acceptation : annuler tout de suite,
            # sinon le goal tourne jusqu'au bout sans personne pour l'arrêter.
            if task.cancelled:
                handle.cancel_goal_async()

        result_future = handle.get_result_async()
        wrapper = self._wait_future(
            result_future,
            timeout=self.action_wait_timeout_sec,
            progress_at=lambda: last_progress[0])
        with self.lock:
            setattr(self, handle_attr, None)
        return wrapper.result if wrapper is not None else None

    @staticmethod
    def _wait_future(future, timeout, progress_at=None):
        deadline = time.monotonic() + timeout
        while True:
            if future.done():
                return future.result()
            now = time.monotonic()
            if progress_at is not None:
                deadline = max(deadline, progress_at() + timeout)
            if now >= deadline:
                return None
            time.sleep(0.01)

    # ------------------------------------------------------------------ état

    def _publish_scheduler(self):
        msg = SchedulerState()
        with self.lock:
            active = self.active
            pending = [t for _, _, t in sorted(self.queue)]
        msg.idle = active is None
        if active is not None:
            msg.active = self._to_status(active)
        msg.queue = [self._to_status(t) for t in pending]
        self.scheduler_pub.publish(msg)

    @staticmethod
    def _to_status(task):
        status = TaskStatus()
        status.task_id = task.task_id
        status.priority = task.priority
        status.kind = task.kind
        status.state = task.state
        status.text = task.text
        return status

    def destroy_node(self):
        self.shutdown = True
        with self.lock:
            self.lock.notify_all()
        super().destroy_node()


def main(args=None):
    rclpy.init(args=args)
    node = OrchestratorNode()
    # MultiThreadedExecutor : le thread d'ordonnancement attend des futures d'action
    # qui ne se résolvent que si l'exécuteur tourne en parallèle.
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
