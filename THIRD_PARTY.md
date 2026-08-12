# Composants tiers et modèles

Le code source de Mira est distribué sous Apache-2.0. Cette licence ne s'étend pas
automatiquement aux modèles, voix, poids, services ou assets utilisés avec Mira.

| Composant | Distribution par Mira | Action avant redistribution |
|---|---:|---|
| Pocket TTS (code Kyutai, MIT) | téléchargé à l'installation | conserver les mentions du projet et respecter les conditions d'utilisation des poids |
| Voix Estelle `developpeuse-3.wav` | téléchargée à l'installation | CC0 d'après la fiche officielle `kyutai/tts-voices` |
| pyannote et ses modèles | non | accepter les conditions Hugging Face applicables |
| Faster Whisper | non | vérifier la licence du modèle choisi |
| Ollama et modèles LLM | non | vérifier chaque licence de modèle |

Le script `scripts/download-models.sh` précharge Pocket TTS et Estelle depuis leurs
sources au lieu d'incorporer leurs poids au dépôt. Ne commitez pas les caches de modèles.

Sources : [Pocket TTS](https://github.com/kyutai-labs/pocket-tts) et catalogue
[Kyutai TTS Voices](https://huggingface.co/kyutai/tts-voices).
