'use client';

/**
 * Pont WebSocket vers ui_bridge_node (ws://<host>:8765).
 *
 * Deux voies séparées, volontairement :
 *  - état "textuel" (transcript, réponse, planificateur, mute...) : peu fréquent,
 *    porté par du state React classique via le contexte — un re-render occasionnel
 *    ne coûte rien.
 *  - 'face' et 'level' : potentiellement plusieurs messages par seconde (le niveau
 *    audio suit l'enveloppe de la voix par blocs de 45ms côté tts_node). Les faire
 *    passer par du state React re-render-erait tout l'arbre à chaque paquet. On les
 *    diffuse plutôt via un EventTarget que l'avatar/l'orbe consomment directement et
 *    appliquent en impératif via des propriétés CSS, hors du cycle
 *    de rendu React.
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';

const RobotSocketContext = createContext(null);

const DEFAULT_SCHEDULER = { active: null, queue: [] };

export function RobotSocketProvider({ wsUrl, children }) {
  const [canConnect, setCanConnect] = useState(false);
  const [connStatus, setConnStatus] = useState('connexion...');
  const [systemState, setSystemState] = useState('idle');
  const [agentEnabled, setAgentEnabled] = useState(false);
  // Deux coupures indépendantes : `muted` = micro (entrée), `mutedOutput` = voix
  // (sortie). Côté robot ce sont deux topics distincts, cf. ui_bridge_node.
  const [muted, setMuted] = useState(false);
  const [mutedOutput, setMutedOutput] = useState(false);
  // Les deux sources visuelles sont privées par défaut. Leur activation exige une
  // action explicite de l'utilisateur à chaque démarrage de l'application.
  const [cameraEnabled, setCameraEnabled] = useState(false);
  const [screenShareActive, setScreenShareActive] = useState(false);
  const [transcript, setTranscript] = useState('');
  const [response, setResponse] = useState('');
  const [scheduler, setScheduler] = useState(DEFAULT_SCHEDULER);

  const socketRef = useRef(null);
  const screenCaptureRef = useRef(null);
  const busRef = useRef(typeof EventTarget !== 'undefined' ? new EventTarget() : null);
  // Messages saisis avant que le socket soit ouvert (ou pendant une reconnexion).
  const pendingRef = useRef([]);

  // Laisse React terminer l'hydratation du sous-arbre avant qu'un bridge local très
  // rapide puisse changer `connStatus`. Sans ce décalage d'une tâche, les attributs
  // `disabled` des contrôles peuvent changer pendant leur hydratation.
  useEffect(() => {
    const timer = setTimeout(() => setCanConnect(true), 0);
    return () => clearTimeout(timer);
  }, []);

  useEffect(() => {
    // '' au tout premier rendu (avant que app/page.js ne connaisse le host, résolu
    // après hydratation) — se reconnecte automatiquement dès que la vraie URL arrive,
    // via la dépendance [wsUrl] de cet effet.
    if (!wsUrl || !canConnect) return undefined;

    let cancelled = false;
    let retryTimer = null;

    function connect() {
      if (cancelled) return;
      const ws = new WebSocket(wsUrl);
      socketRef.current = ws;

      ws.onopen = () => {
        if (socketRef.current !== ws) return;  // socket périmé (remontage React)
        setConnStatus('connecté');
        // Rejoue ce qui a été saisi pendant que la connexion était en train de se
        // (r)établir : sans ça le message serait perdu SANS AUCUN signe, l'utilisateur
        // voyant juste son champ se vider sans réponse.
        const queued = pendingRef.current;
        pendingRef.current = [];
        for (const payload of queued) ws.send(JSON.stringify(payload));
      };
      ws.onclose = () => {
        // Un socket abandonné (StrictMode/Fast Refresh en montent deux) ne doit ni
        // écraser l'état affiché ni relancer une boucle de reconnexion parallèle.
        if (socketRef.current !== ws) return;
        setConnStatus('déconnecté — reconnexion...');
        setAgentEnabled(false);
        retryTimer = setTimeout(connect, 1500);
      };
      ws.onerror = () => ws.close();
      ws.onmessage = (event) => {
        let msg;
        try { msg = JSON.parse(event.data); } catch { return; }

        switch (msg.type) {
          case 'state':
            setSystemState(msg.state);
            if (msg.state === 'listening') { setTranscript(''); setResponse(''); }
            busRef.current?.dispatchEvent(new CustomEvent('state', { detail: msg.state }));
            busRef.current?.dispatchEvent(new CustomEvent('talking', { detail: msg.state === 'speaking' }));
            break;
          case 'power':
            setAgentEnabled(Boolean(msg.enabled));
            if (!msg.enabled) {
              setSystemState('stopped');
              setTranscript('');
              setResponse('');
              setScheduler(DEFAULT_SCHEDULER);
            }
            busRef.current?.dispatchEvent(
              new CustomEvent('power', { detail: Boolean(msg.enabled) }));
            break;
          case 'transcript':
            setTranscript(msg.text);
            break;
          case 'intent':
            setResponse(msg.text);
            busRef.current?.dispatchEvent(new CustomEvent('intent', {
              detail: { text: msg.text, tools: Array.isArray(msg.tools) ? msg.tools : [] },
            }));
            break;
          case 'scheduler':
            setScheduler({ active: msg.active, queue: msg.queue });
            break;
          case 'mute':
            setMuted(msg.muted);
            break;
          case 'mute_output':
            setMutedOutput(msg.muted);
            break;
          case 'camera':
            setCameraEnabled(Boolean(msg.enabled));
            break;
          case 'screen_share':
            setScreenShareActive(Boolean(msg.active));
            break;
          case 'user_text':
            // Instruction tapée : pas de passage par le micro, donc pas de
            // `transcript` — c'est cet écho qui l'affiche dans le fil.
            busRef.current?.dispatchEvent(new CustomEvent('user_text', { detail: msg.text }));
            break;
          case 'partial':
            busRef.current?.dispatchEvent(new CustomEvent('partial', { detail: msg.text }));
            break;
          case 'face':
            busRef.current?.dispatchEvent(new CustomEvent('face', { detail: msg.emotion }));
            break;
          case 'level':
            busRef.current?.dispatchEvent(new CustomEvent('level', { detail: msg.v }));
            break;
          case 'viseme':
            busRef.current?.dispatchEvent(new CustomEvent('viseme', { detail: msg.v }));
            break;
          case 'viseme_shape':
            busRef.current?.dispatchEvent(new CustomEvent('viseme_shape', { detail: msg.v }));
            break;
          case 'memory_browse_result':
            busRef.current?.dispatchEvent(
              new CustomEvent('memory_browse_result', { detail: { kind: msg.kind, items: msg.items } }));
            break;
          case 'memory_delete_result':
            busRef.current?.dispatchEvent(
              new CustomEvent('memory_delete_result', { detail: { name: msg.name, ok: msg.ok } }));
            break;
          default:
            break;
        }
      };
    }

    connect();
    return () => {
      cancelled = true;
      if (retryTimer) clearTimeout(retryTimer);
      socketRef.current?.close();
    };
  }, [wsUrl, canConnect]);

  const transmit = useCallback((payload) => {
    const ws = socketRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(payload));
      return;
    }
    // Une image est un état instantané : la conserver pendant une déconnexion la
    // rendrait périmée et ferait grossir la file de plusieurs Mo en quelques minutes.
    if (payload?.type === 'visual_frame') return;
    // Socket pas (encore) prêt : on met en file plutôt que de jeter le message.
    // C'est ce silence qui faisait « disparaître » les instructions tapées.
    pendingRef.current.push(payload);
  }, []);

  // Le composant de partage enregistre ici sa fonction de capture. Pour une
  // instruction tapée, l'image est envoyée juste AVANT le texte sur le même socket :
  // le tour cognitif voit ainsi exactement l'écran présent au moment de la question.
  const registerScreenCapture = useCallback((capture) => {
    screenCaptureRef.current = capture;
    return () => {
      if (screenCaptureRef.current === capture) screenCaptureRef.current = null;
    };
  }, []);

  const send = useCallback(async (payload) => {
    if (payload?.type === 'interrupt' && payload.text && screenCaptureRef.current) {
      try {
        const frame = await screenCaptureRef.current({ force: true });
        if (frame) transmit(frame);
      } catch {
        // Une capture manquée ne doit jamais empêcher l'instruction de partir.
      }
    }
    transmit(payload);
  }, [transmit]);

  const subscribe = useCallback((type, handler) => {
    const bus = busRef.current;
    if (!bus) return () => {};
    const listener = (event) => handler(event.detail);
    bus.addEventListener(type, listener);
    return () => bus.removeEventListener(type, listener);
  }, []);

  // Événement purement client (ex. « charger cette conversation dans le fil ») : passe
  // par le même bus que les messages du robot, pour que les composants n'aient qu'un
  // seul mécanisme d'abonnement à connaître.
  const emit = useCallback((type, detail) => {
    busRef.current?.dispatchEvent(new CustomEvent(type, { detail }));
  }, []);

  const value = useMemo(() => ({
    connStatus, systemState, agentEnabled, muted, mutedOutput, cameraEnabled, screenShareActive,
    transcript, response, scheduler, send, subscribe, emit, registerScreenCapture,
  }), [connStatus, systemState, agentEnabled, muted, mutedOutput, cameraEnabled, screenShareActive,
    transcript, response, scheduler, send, subscribe, emit, registerScreenCapture]);

  return (
    <RobotSocketContext.Provider value={value}>{children}</RobotSocketContext.Provider>
  );
}

export function useRobotSocket() {
  const ctx = useContext(RobotSocketContext);
  if (!ctx) throw new Error('useRobotSocket doit être utilisé sous RobotSocketProvider');
  return ctx;
}
