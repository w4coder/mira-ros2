# Composants tiers et modèles

Le code source de Mira est distribué sous Apache-2.0. Cette licence ne s'étend pas
automatiquement aux modèles, voix, poids, services ou assets utilisés avec Mira.

| Composant | Distribution par Mira | Action avant redistribution |
|---|---:|---|
| Voix Piper `fr_FR-upmc-medium` | téléchargée à l'installation | vérifier la fiche et la licence du modèle |
| pyannote et ses modèles | non | accepter les conditions Hugging Face applicables |
| Faster Whisper | non | vérifier la licence du modèle choisi |
| Ollama et modèles LLM | non | vérifier chaque licence de modèle |

Le script `scripts/download-models.sh` télécharge la voix depuis sa source au lieu de
l'incorporer au dépôt. Ne commitez pas les fichiers `.onnx` téléchargés.
