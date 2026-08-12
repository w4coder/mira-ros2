'use client';

import { useEffect, useRef } from 'react';
import { useRobotSocket } from '@/lib/robotSocket';

const STATE_CONTENT = {
  idle: {
    kicker: 'PRÊT',
    title: 'Que puis-je faire<br>pour vous ?',
    description: 'Parlez, je vous écoute en continu',
  },
  listening: {
    kicker: 'JE VOUS ÉCOUTE',
    title: 'Je suis<br>tout ouïe.',
    description: 'Continuez, je vous suis',
  },
  thinking: {
    kicker: 'JE RÉFLÉCHIS',
    title: 'Un instant,<br>j’y réfléchis.',
    description: 'J’analyse votre demande',
  },
  speaking: {
    kicker: 'JE VOUS RÉPONDS',
    title: 'Voici ce que<br>j’ai à dire.',
    description: 'Vous pouvez m’interrompre à tout moment',
  },
  stopped: {
    kicker: 'AGENT ARRÊTÉ',
    title: 'En veille,<br>mais opérationnel.',
    description: 'Aucune entrée audio, texte ou image n’est traitée',
  },
  error: {
    kicker: 'CONNEXION PERDUE',
    title: 'Je ne suis plus<br>connecté.',
    description: 'Vérifiez que les services du robot tournent',
  },
};

const WAVEFORM_BARS = 20;

export default function VoiceStage() {
  const {
    connStatus, systemState, agentEnabled, muted,
    transcript, response, subscribe, send,
  } = useRobotSocket();
  const stageRef = useRef(null);
  const waveformRef = useRef(null);

  const connected = connStatus === 'connecté';
  const displayState = !connected ? 'error' : agentEnabled ? systemState : 'stopped';
  const content = STATE_CONTENT[displayState] || STATE_CONTENT.idle;

  // Amplitude vocale réelle (/robot/speech/level, plusieurs paquets/s) : pilote la
  // bouche de l'avatar (--mouth-open) et les barres du waveform, en impératif pour ne
  // pas re-render tout l'arbre React à chaque paquet.
  useEffect(() => subscribe('level', (v) => {
    if (stageRef.current) stageRef.current.style.setProperty('--mouth-open', String(v));
    const bars = waveformRef.current?.children;
    if (!bars) return;
    const t = performance.now() / 130;
    for (let i = 0; i < bars.length; i++) {
      const phase = 0.35 + 0.65 * Math.abs(Math.sin(i * 1.7 + t));
      bars[i].style.transform = `scaleY(${Math.max(1, v * phase * 7)})`;
    }
  }), [subscribe]);

  function handleOrbClick() {
    if (!connected) return;
    if (!agentEnabled) {
      send({ type: 'power', enabled: true });
      return;
    }
    if (systemState === 'idle') {
      send({ type: 'mute', muted: !muted });
      return;
    }
    send({ type: 'interrupt', text: '' });
  }

  const orbLabel = !connected
    ? 'Robot indisponible'
    : !agentEnabled
      ? 'Démarrer l’agent'
      : systemState === 'idle'
      ? (muted ? 'Réactiver le micro' : 'Couper le micro')
      : 'Interrompre';

  useEffect(() => {
    function onKeyDown(event) {
      if (event.target.matches('input, textarea, select')) return;
      if (agentEnabled && event.code === 'KeyM') {
        event.preventDefault();
        send({ type: 'mute', muted: !muted });
      }
      if (agentEnabled && event.code === 'Escape') {
        send({ type: 'interrupt', text: '' });
      }
    }
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [agentEnabled, muted, send]);

  return (
    <section
      ref={stageRef}
      className="voice-stage"
      id="voice-stage"
      tabIndex={-1}
      aria-labelledby="voice-title"
    >
      <div className="stage-topline">
        <span className="stage-label">
          CRISS · {agentEnabled ? 'SESSION EN DIRECT' : 'MODE ARRÊTÉ'}
        </span>
      </div>

      <div className="voice-content">
        <div className="status-copy" aria-live="polite" aria-atomic="true">
          <p className="state-kicker">{content.kicker}</p>
          <h2 id="voice-title" dangerouslySetInnerHTML={{ __html: content.title }} />
          <p className="state-description">{content.description}</p>
        </div>

        <button
          className="voice-orb"
          type="button"
          aria-label={orbLabel}
          aria-pressed={agentEnabled}
          disabled={!connected}
          onClick={handleOrbClick}
        >
          <span className="avatar-aura avatar-aura--outer" aria-hidden="true"></span>
          <span className="avatar-aura avatar-aura--inner" aria-hidden="true"></span>

          <span className="listen-wave listen-wave--left" aria-hidden="true">
            <i></i><i></i><i></i>
          </span>
          <span className="listen-wave listen-wave--right" aria-hidden="true">
            <i></i><i></i><i></i>
          </span>

          <span className="avatar-thought" aria-hidden="true">
            <i></i><i></i><i></i>
          </span>
          <span className="avatar-alert" aria-hidden="true">!</span>

          <span className="avatar-shadow" aria-hidden="true"></span>
          <span className="avatar-neck" aria-hidden="true"></span>
          <span className="avatar-head" aria-hidden="true">
            <span className="avatar-shine"></span>
            <span className="avatar-brow avatar-brow--left"></span>
            <span className="avatar-brow avatar-brow--right"></span>
            <span className="avatar-eye avatar-eye--left"><i></i></span>
            <span className="avatar-eye avatar-eye--right"><i></i></span>
            <span className="avatar-nose"></span>
            <span className="avatar-cheek avatar-cheek--left"></span>
            <span className="avatar-cheek avatar-cheek--right"></span>
            <span className="avatar-mouth"><i></i></span>
          </span>
        </button>

        <div className="waveform" ref={waveformRef} aria-hidden="true">
          {Array.from({ length: WAVEFORM_BARS }).map((_, i) => (
            <span key={i}></span>
          ))}
        </div>

        <div className="live-transcript" aria-live="polite">
          <span className="live-transcript__label">TRANSCRIPTION</span>
          <p>
            {transcript && `« ${transcript} »`}
            {!transcript && response}
            {!transcript && !response && (
              agentEnabled ? 'En attente de votre voix…' : 'Démarrez l’agent pour interagir.'
            )}
          </p>
        </div>
      </div>

      <div className="stage-footer">
        <div className="shortcut-hint">
          {agentEnabled && <><kbd>M</kbd><span>Micro</span></>}
        </div>
        <button
          className={`end-session ${agentEnabled ? '' : 'end-session--start'}`}
          type="button"
          disabled={!connected}
          aria-pressed={agentEnabled}
          onClick={() => send({ type: 'power', enabled: !agentEnabled })}
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M12 2v9M6.4 5.6a8 8 0 1 0 11.2 0" />
          </svg>
          <span>{agentEnabled ? 'Arrêter' : 'Démarrer'}</span>
        </button>
        <div className="shortcut-hint shortcut-hint--right">
          {agentEnabled && <><kbd>ESC</kbd><span>Interrompre</span></>}
        </div>
      </div>
    </section>
  );
}
