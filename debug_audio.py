import numpy as np
import sounddevice as sd
from openwakeword.model import Model

SAMPLE_RATE = 16000
CHUNK = 1280

print("Chargement du modèle...")
model = Model(wakeword_models=['hey_jarvis'], inference_framework='onnx')
print("Prêt. Parle maintenant (dis 'hey jarvis' plusieurs fois). Ctrl+C pour arrêter.\n")


def callback(indata, frames, time_info, status):
    if status:
        print("status:", status)
    chunk = indata[:, 0].copy()
    rms = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))
    preds = model.predict(chunk)
    score = max(preds.values()) if preds else 0.0
    bar = "#" * min(int(rms / 200), 40)
    print(f"rms={rms:7.1f} {bar:<40} score={score:.3f}")


with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype='int16',
                     blocksize=CHUNK, callback=callback):
    try:
        while True:
            sd.sleep(200)
    except KeyboardInterrupt:
        pass
