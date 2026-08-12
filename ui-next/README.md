# Interface web de Mira

Application Next.js 16 affichant l'état ROS 2 reçu depuis le bridge WebSocket local.
La documentation générale, l'installation et la sécurité sont décrites dans le
[README racine](../README.md).

```bash
npm ci
npm run dev
```

Par défaut, l'interface se connecte à `ws://localhost:8765`. Les variables publiques
`NEXT_PUBLIC_ROBOT_WS_PORT` et `NEXT_PUBLIC_ROBOT_WS_TOKEN` permettent d'adapter ce
point d'accès. Ne déployez pas l'interface publique sans reverse proxy TLS et contrôle
d'accès.
