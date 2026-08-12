'use client';

import { useRobotSocket } from '@/lib/robotSocket';
import ScreenShare from './ScreenShare';

export default function TopBar() {
  const {
    connStatus, agentEnabled, muted, mutedOutput, cameraEnabled, send,
  } = useRobotSocket();
  const connected = connStatus === 'connecté';
  const statusLabel = connected
    ? `agent ${agentEnabled ? 'démarré' : 'arrêté'}`
    : connStatus;

  return (
    <header className="topbar">
      <span className="brand" aria-label="Mira">
        <span className="brand__mark" aria-hidden="true">
          <span></span><span></span><span></span>
        </span>
        <span>MIRA</span>
      </span>

      <div className="topbar__center" aria-label="Statut de connexion au robot">
        <span
          className={`system-dot ${
            !connected ? 'system-dot--off' : agentEnabled ? '' : 'system-dot--stopped'
          }`}
          aria-hidden="true"
        ></span>
        <span>{statusLabel}</span>
      </div>

      <div className="topbar__actions">
        <ScreenShare />

        {/* Caméra — libère réellement le périphérique et arrête le flux ROS. */}
        <button
          className={`icon-button ${cameraEnabled ? '' : 'icon-button--active'}`}
          type="button"
          disabled={!connected || !agentEnabled}
          aria-label={cameraEnabled ? 'Désactiver la caméra' : 'Activer la caméra'}
          aria-pressed={!cameraEnabled}
          title={cameraEnabled ? 'Désactiver la caméra' : 'Réactiver la caméra'}
          onClick={() => send({ type: 'camera', enabled: !cameraEnabled })}
        >
          {!cameraEnabled && <span className="notification-dot" aria-hidden="true"></span>}
          {cameraEnabled ? (
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <rect x="3" y="6" width="13" height="12" rx="3" />
              <path d="m16 10 5-3v10l-5-3Z" />
            </svg>
          ) : (
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <rect x="3" y="6" width="13" height="12" rx="3" />
              <path d="m16 10 5-3v10l-5-3ZM3 3l18 18" />
            </svg>
          )}
        </button>

        {/* Micro (entrée) — coupe ce que le robot ENTEND */}
        <button
          className={`icon-button ${muted ? 'icon-button--active' : ''}`}
          type="button"
          disabled={!connected || !agentEnabled}
          aria-label={muted ? 'Réactiver le micro' : 'Couper le micro'}
          aria-pressed={muted}
          title={muted ? 'Micro coupé — le robot n’entend rien' : 'Couper le micro'}
          onClick={() => send({ type: 'mute', muted: !muted })}
        >
          {muted && <span className="notification-dot" aria-hidden="true"></span>}
          {muted ? (
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M3 3l18 18M9 9v3a3 3 0 0 0 4.24 2.72M15 9.34V6a3 3 0 0 0-5.94-.6" />
              <path d="M19 11v1a7 7 0 0 1-1.13 3.83M5 11v1a7 7 0 0 0 7 7c.68 0 1.34-.09 1.96-.27M12 19v3M8 22h8" />
            </svg>
          ) : (
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3Z" />
              <path d="M19 11v1a7 7 0 0 1-14 0v-1M12 19v3M8 22h8" />
            </svg>
          )}
        </button>

        {/* Haut-parleur (sortie) — coupe la VOIX du robot, la réponse reste lisible */}
        <button
          className={`icon-button ${mutedOutput ? 'icon-button--active' : ''}`}
          type="button"
          disabled={!connected || !agentEnabled}
          aria-label={mutedOutput ? 'Réactiver la voix' : 'Couper la voix'}
          aria-pressed={mutedOutput}
          title={mutedOutput ? 'Voix coupée — réponses en texte seulement' : 'Couper la voix'}
          onClick={() => send({ type: 'mute_output', muted: !mutedOutput })}
        >
          {mutedOutput && <span className="notification-dot" aria-hidden="true"></span>}
          {mutedOutput ? (
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M11 5 6 9H2v6h4l5 4V5Z" />
              <path d="m16 9 6 6M22 9l-6 6" />
            </svg>
          ) : (
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M11 5 6 9H2v6h4l5 4V5Z" />
              <path d="M15.5 8.5a5 5 0 0 1 0 7M18.5 5.5a9 9 0 0 1 0 13" />
            </svg>
          )}
        </button>
      </div>
    </header>
  );
}
