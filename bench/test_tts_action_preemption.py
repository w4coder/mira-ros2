#!/usr/bin/env python3
"""Vérifie directement la préemption de `/robot/speech/speak`, sans cognition."""

import time

import rclpy
from rclpy.action import ActionClient
from rclpy.node import Node
from robot_msgs.action import Speak
from std_msgs.msg import Float32


LONG_TEXT = (
    "Je commence une réponse volontairement longue pour vérifier la coupure. "
    "Cette deuxième phrase doit être interrompue avant sa fin. "
    "Une troisième phrase garantit que le test dispose de suffisamment de temps."
)


class Probe(Node):
    def __init__(self):
        super().__init__('tts_action_preemption_probe')
        self.client = ActionClient(self, Speak, '/robot/speech/speak')
        self.heard_audio = False
        self.last_loud_at = 0.0
        self.create_subscription(Float32, '/robot/speech/level', self.on_level, 50)

    def on_level(self, msg):
        if msg.data > 0.01:
            self.heard_audio = True
            self.last_loud_at = time.monotonic()

    def wait_for(self, predicate, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            rclpy.spin_once(self, timeout_sec=0.02)
            if predicate():
                return True
        return False

    def send(self, text):
        goal = Speak.Goal()
        goal.text = text
        goal.emotion = 'neutral'
        future = self.client.send_goal_async(goal)
        if not self.wait_for(future.done, 5.0):
            raise TimeoutError('Le serveur n’accepte pas le goal TTS.')
        handle = future.result()
        if not handle.accepted:
            raise RuntimeError('Goal TTS refusé.')
        return handle


def main():
    rclpy.init()
    probe = Probe()
    try:
        if not probe.client.wait_for_server(timeout_sec=5.0):
            raise TimeoutError('Action /robot/speech/speak indisponible.')

        first = probe.send(LONG_TEXT)
        if not probe.wait_for(lambda: probe.heard_audio, 10.0):
            raise TimeoutError('Aucun bloc audio produit pour le premier goal.')

        started_at = time.monotonic()
        while time.monotonic() - started_at < 0.5:
            rclpy.spin_once(probe, timeout_sec=0.02)

        preempted_at = time.monotonic()
        second = probe.send('Interruption réussie.')
        first_result_future = first.get_result_async()
        second_result_future = second.get_result_async()
        if not probe.wait_for(first_result_future.done, 10.0):
            raise TimeoutError('Le premier goal ne se termine pas après préemption.')
        first_result_delay = time.monotonic() - preempted_at
        if not probe.wait_for(second_result_future.done, 15.0):
            raise TimeoutError('Le second goal ne se termine pas.')

        first_result = first_result_future.result().result
        second_result = second_result_future.result().result
        print(f'Premier goal completed={first_result.completed}')
        print(f'Premier texte réellement prononcé="{first_result.spoken_text}"')
        print(f'Second goal completed={second_result.completed}')
        print(
            'Délai de libération du premier goal='
            f'{first_result_delay * 1000:.0f} ms'
        )

        if first_result.completed:
            raise RuntimeError('Le premier goal aurait dû être préempté.')
        if not second_result.completed:
            raise RuntimeError('Le second goal aurait dû se terminer.')
    finally:
        probe.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
