# Architecture

```mermaid
flowchart LR
  Mic[Microphone] --> Audio[Audio + wake word]
  Audio --> STT[Transcription]
  STT --> Orchestrator[Orchestrateur]
  Camera[Caméra / écran] --> Vision[Vision]
  Vision --> Cognition[Cognition locale]
  Orchestrator --> Cognition
  Memory[(Vault Markdown\n+ index jetable)] <--> Cognition
  Cognition --> TTS[Synthèse vocale]
  TTS --> Speaker[Haut-parleur]
  Orchestrator <--> Bridge[Bridge WebSocket local]
  Bridge <--> UI[Interface Next.js]
```

Les contrats ROS sont dans `src/robot_msgs`. Les nœuds Python sont isolés dans
`src/robot_perception`. L'interface ne parle jamais directement aux modèles : elle
passe par `ui_bridge_node` et les topics/services ROS.

La mémoire Markdown est la source de vérité. Chroma est un index local reconstructible
et ne doit ni être sauvegardé dans Git ni traité comme une sauvegarde canonique.
