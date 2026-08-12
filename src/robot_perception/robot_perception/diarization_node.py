import os
import threading
import time

import numpy as np
import rclpy
import torch
from pyannote.audio import Pipeline
from rclpy.node import Node
from robot_msgs.msg import SpeakerSegment, SpeakerSegmentArray
from std_msgs.msg import Bool, Int16MultiArray

SAMPLE_RATE = 16000
CHUNK_SAMPLES = 1280
CHUNK_DURATION = CHUNK_SAMPLES / SAMPLE_RATE
MIN_AUDIO_SEC = 1.0  # sous ce seuil, la diarization n'est pas fiable


class DiarizationNode(Node):
    def __init__(self):
        super().__init__('diarization_node')

        self.declare_parameter('pipeline_name', 'pyannote/speaker-diarization-community-1')
        self.declare_parameter('device', os.environ.get('MIRA_DIARIZATION_DEVICE', 'cpu'))
        self.declare_parameter('silence_threshold_rms', 320.0)
        self.declare_parameter('silence_duration_sec', 1.0)
        self.declare_parameter('min_listen_sec', 0.5)
        self.declare_parameter('max_listen_sec', 10.0)

        pipeline_name = self.get_parameter('pipeline_name').value
        device = self.get_parameter('device').value
        self.silence_threshold_rms = self.get_parameter('silence_threshold_rms').value
        self.silence_chunks_needed = max(
            1, int(self.get_parameter('silence_duration_sec').value / CHUNK_DURATION)
        )
        self.min_listen_sec = self.get_parameter('min_listen_sec').value
        self.max_listen_sec = self.get_parameter('max_listen_sec').value

        token_path = os.path.expanduser('~/.cache/huggingface/token')
        token = open(token_path).read().strip() if os.path.exists(token_path) else None

        self.get_logger().info(f'Chargement pipeline diarization "{pipeline_name}"...')
        self.pipeline = Pipeline.from_pretrained(pipeline_name, token=token)
        self.pipeline.to(torch.device(device))
        self.get_logger().info(f'Pipeline diarization chargé sur {device}.')

        self.segments_pub = self.create_publisher(
            SpeakerSegmentArray, '/robot/audio/speaker_segments', 10
        )

        self.create_subscription(Bool, '/robot/audio/wake_event', self.on_wake_event, 10)
        self.create_subscription(
            Int16MultiArray, '/robot/audio/raw_chunk', self.on_audio_chunk, 10
        )

        self.listening = False
        self.processing = False
        self.buffer = []
        self.silence_chunks = 0
        self.listen_start = 0.0

        self.get_logger().info('diarization_node prêt (en attente de wake_event).')

    def on_wake_event(self, msg):
        if not msg.data or self.listening or self.processing:
            return
        self.listening = True
        self.buffer = []
        self.silence_chunks = 0
        self.listen_start = time.monotonic()

    def on_audio_chunk(self, msg):
        if not self.listening:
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
            self._stop_and_diarize()

    def _stop_and_diarize(self):
        self.listening = False
        self.processing = True
        audio_buffer = self.buffer
        self.buffer = []
        threading.Thread(target=self._diarize, args=(audio_buffer,), daemon=True).start()

    def _diarize(self, audio_buffer):
        try:
            audio = np.concatenate(audio_buffer).astype(np.float32) / 32768.0
            duration = len(audio) / SAMPLE_RATE
            if duration < MIN_AUDIO_SEC:
                self.get_logger().info(f'Audio trop court ({duration:.2f}s), diarization ignorée.')
                return

            waveform = torch.from_numpy(audio).unsqueeze(0)
            result = self.pipeline({'waveform': waveform, 'sample_rate': SAMPLE_RATE})
            annotation = result.speaker_diarization

            msg = SpeakerSegmentArray()
            msg.header.stamp = self.get_clock().now().to_msg()
            msg.header.frame_id = 'mic'

            segments = []
            for turn, _, speaker in annotation.itertracks(yield_label=True):
                seg = SpeakerSegment()
                seg.start = float(turn.start)
                seg.end = float(turn.end)
                seg.speaker_id = str(speaker)
                segments.append(seg)
            msg.segments = segments

            self.segments_pub.publish(msg)
            self.get_logger().info(f'Diarization: {len(segments)} segment(s) locuteur détecté(s).')
        except Exception as exc:
            self.get_logger().error(f'Erreur diarization: {exc}')
        finally:
            self.processing = False


def main(args=None):
    rclpy.init(args=args)
    node = DiarizationNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
