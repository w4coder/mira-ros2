# Cas d'utilisation

## Conversation vocale interrompable

![Mira à l'écoute](assets/mira-listening.png)

1. Mira détecte le mot de réveil.
2. La transcription est routée vers l'orchestrateur.
3. La réponse est générée puis prononcée progressivement par Pocket TTS,
   avec la voix française Estelle par défaut.
4. Une nouvelle intervention peut interrompre ou réorienter la réponse.

## Mémoire contrôlable

![Panneau de mémoire avec données fictives](assets/mira-memory.png)

Les faits durables sont conservés en Markdown lisible. L'utilisateur peut parcourir
et supprimer les éléments depuis l'interface. Les conversations réelles ne figurent
jamais dans la démonstration ni dans le dépôt.

## Contexte visuel volontaire

La caméra et le partage d'écran restent inactifs jusqu'à une action explicite. Une
capture d'écran peut accompagner une question, avec recadrage côté navigateur.

## Démonstration sans matériel

```bash
mira demo
```

Ce mode rejoue un échange fictif via un bridge WebSocket local. Il sert aux captures,
aux revues UI et aux présentations sans accéder aux périphériques ou aux modèles.
La vidéo publiée dans le README inclut une piste produite par Pocket TTS/Estelle ;
sa régénération charge donc ce modèle localement.

### Reproduire les médias de documentation

```bash
bash scripts/capture-docs.sh
```

Les fichiers produits sont placés dans `docs/assets/`. Relisez chaque média avant de
le publier afin de vérifier qu'aucune notification du système n'y apparaît.
