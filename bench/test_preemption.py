"""Banc d'essai bout-en-bout de la préemption (phase 7), sans micro.

Joue le rôle de l'utilisateur sur `/robot/system/interrupt` et mesure ce qui compte :
le **délai de coupure**, c'est-à-dire le temps entre l'ordre d'arrêt et le silence réel.
C'est la seule métrique que l'utilisateur perçoit ; tout le reste (annulation du goal,
libération du GPU) est invisible s'il continue d'entendre la voix.

Prérequis : cognition_node, tts_node et orchestrator_node lancés.

    python3 test_preemption.py            # les trois scénarios
    python3 test_preemption.py stop       # un seul
"""
import sys
import time

import rclpy
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from robot_msgs.msg import Intent, SchedulerState, TaskStatus
from std_msgs.msg import Float32, String

LONGUE_QUESTION = ("Explique-moi en détail comment fonctionne un moteur à explosion, "
                   "étape par étape.")
SILENCE_CONFIRME_SEC = 0.4  # durée de silence continu qui vaut « il s'est vraiment tu »


class Probe(Node):
    def __init__(self):
        super().__init__('preemption_probe')
        self.interrupt_pub = self.create_publisher(String, '/robot/system/interrupt', 10)
        self.create_subscription(Float32, '/robot/speech/level', self.on_level, 50)
        self.create_subscription(String, '/robot/speech/spoken', self.on_spoken, 10)
        self.create_subscription(Intent, '/robot/cognition/intent', self.on_intent, 10)
        self.create_subscription(
            SchedulerState, '/robot/system/scheduler', self.on_scheduler, 10)

        self.last_loud_ts = 0.0
        self.speaking = False
        self.spoken = []
        self.intents = []
        self.actives = []
        self.scheduler = None

    def on_level(self, msg):
        if msg.data > 0.01:
            self.last_loud_ts = time.monotonic()
            self.speaking = True

    def on_spoken(self, msg):
        self.spoken.append((time.monotonic(), msg.data))

    def on_intent(self, msg):
        self.intents.append(msg.response_text)

    def on_scheduler(self, msg):
        self.scheduler = msg
        if not msg.idle:
            entree = (msg.active.priority, msg.active.text)
            if not self.actives or self.actives[-1] != entree:
                self.actives.append(entree)

    # -------------------------------------------------------------- utilitaires

    def send(self, text=''):
        self.interrupt_pub.publish(String(data=text))

    def wait_until(self, predicate, timeout, label):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.01)
        print(f'    ⏱ timeout en attendant : {label} '
              f'(parle={self.speaking}, dernier son il y a '
              f'{time.monotonic() - self.last_loud_ts:.1f}s)')
        return False

    def wait_speaking(self, timeout=60.0):
        self.speaking = False
        return self.wait_until(lambda: self.speaking, timeout, 'le début de la parole')

    def start_turn(self, question, timeout=120.0):
        """Ouvre un scénario proprement : attendre que le robot se soit tu, puis poser
        la question et attendre qu'il ait vraiment commencé à répondre *à celle-ci*.

        Sans ce drainage, la sonde prenait la fin de l'énoncé du scénario précédent
        pour le début du suivant et interrompait une tâche qui n'avait pas encore
        ouvert la bouche — ce qui mesurait tout autre chose que ce qu'on croyait."""
        self.wait_until(
            lambda: (time.monotonic() - self.last_loud_ts) > 1.0, timeout, 'le silence initial')
        self.reset()
        self.send(question)
        if not self.wait_until(lambda: self.intents, timeout, 'la réponse générée'):
            return False
        return self.wait_speaking()

    def wait_silence(self, timeout=15.0):
        """Renvoie l'instant du dernier bloc audio entendu."""
        ok = self.wait_until(
            lambda: self.speaking and (time.monotonic() - self.last_loud_ts) > SILENCE_CONFIRME_SEC,
            timeout, 'le silence')
        return self.last_loud_ts if ok else None

    def reset(self):
        self.spoken.clear()
        self.intents.clear()
        self.actives.clear()
        self.speaking = False


def scenario_stop(probe):
    print('\n[1] Arrêt sec pendant la parole')
    if not probe.start_turn(LONGUE_QUESTION):
        return
    time.sleep(1.5)  # le laisser parler un peu, pour avoir quelque chose à couper

    t0 = time.monotonic()
    probe.send('')  # ordre d'arrêt
    fin = probe.wait_silence()
    if fin is None:
        print('    ÉCHEC : le robot ne s\'est pas arrêté.')
        return

    # Deux mesures distinctes. Le dernier bloc audio peut précéder l'ordre d'arrêt :
    # cela signifie simplement que la coupure est tombée entre deux blocs de 45 ms,
    # donc que plus une seule milliseconde de voix n'est sortie après l'ordre.
    reste = max(0.0, fin - t0)
    print(f'    audio émis après l\'ordre : {1000 * reste:.0f} ms')
    if probe.wait_until(lambda: probe.spoken, 3.0, 'le compte rendu'):
        ts, texte = probe.spoken[-1]
        print(f'    compte rendu de la coupure : {1000 * (ts - t0):.0f} ms')
        print(f'    réellement prononcé : "{texte[:90]}"')
    if probe.intents:
        print(f'    réponse complète prévue : "{probe.intents[-1][:90]}"')


def scenario_adaptation(probe):
    print('\n[2] Instruction LIÉE pendant la parole -> adaptation')
    if not probe.start_turn(LONGUE_QUESTION):
        return
    time.sleep(1.5)

    t0 = time.monotonic()
    probe.send('Non, plutôt le moteur électrique.')
    fin = probe.wait_silence()
    if fin is not None:
        print(f'    délai de coupure : {fin - t0:.2f}s')

    avant = len(probe.intents)
    if not probe.wait_until(lambda: len(probe.intents) > avant, 60.0, 'la réponse adaptée'):
        print('    ÉCHEC : aucune nouvelle réponse.')
        return
    print(f'    réponse adaptée ({time.monotonic() - t0:.1f}s) : "{probe.intents[-1][:110]}"')
    probe.wait_silence(timeout=90.0)


def scenario_independante(probe):
    print('\n[3] Instruction INDÉPENDANTE pendant la parole -> mise en file')
    if not probe.start_turn(LONGUE_QUESTION):
        return
    time.sleep(1.5)

    autre = 'Quelle heure est-il ?'
    probe.send(autre)
    en_file = probe.wait_until(
        lambda: probe.scheduler is not None and len(probe.scheduler.queue) > 0,
        6.0, 'la mise en file')

    if not en_file:
        # Distinguer les deux échecs possibles : l'ordonnanceur n'a pas mis en file,
        # ou le classifieur a jugé la phrase liée (et l'ordonnanceur a donc bien fait
        # d'adapter). Le second n'est pas un bug de la phase 7.
        adapte = any(p == TaskStatus.PRIORITY_USER_INTERRUPT and autre in t
                     for p, t in probe.actives)
        print('    mise en file : NON — ' + (
            'le classifieur a jugé la phrase LIÉE, adaptation (erreur de classement, '
            'pas d\'ordonnancement)' if adapte else 'ÉCHEC de l\'ordonnanceur'))
        return

    print('    mise en file observée : oui')
    if not probe.wait_until(lambda: len(probe.intents) >= 2, 180.0, 'les deux réponses'):
        print('    ÉCHEC : la deuxième réponse n\'est jamais venue.')
        return
    print(f'    1re réponse : "{probe.intents[0][:70]}"')
    print(f'    2e réponse  : "{probe.intents[1][:70]}"')
    probe.wait_silence(timeout=90.0)


SCENARIOS = {'stop': scenario_stop, 'adaptation': scenario_adaptation,
             'independante': scenario_independante}


def main():
    rclpy.init()
    probe = Probe()
    executor = MultiThreadedExecutor()
    executor.add_node(probe)
    import threading
    threading.Thread(target=executor.spin, daemon=True).start()
    time.sleep(1.0)  # laisser les abonnements s'établir

    noms = sys.argv[1:] or list(SCENARIOS)
    try:
        for nom in noms:
            SCENARIOS[nom](probe)
            time.sleep(2.0)
    finally:
        rclpy.shutdown()


if __name__ == '__main__':
    main()
