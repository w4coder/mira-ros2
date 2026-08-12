'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { useRobotSocket } from '@/lib/robotSocket';

const MAX_FRAME_EDGE = 1600;
const AUTO_CAPTURE_MS = 2000;
const CHANGE_THRESHOLD = 7;

const clamp = (value, min = 0, max = 1) => Math.min(max, Math.max(min, value));

function sourceLabel(surface) {
  if (surface === 'monitor') return 'Écran entier';
  if (surface === 'window') return 'Fenêtre';
  if (surface === 'browser') return 'Onglet';
  return 'Surface partagée';
}

export default function ScreenShare() {
  const { agentEnabled, send, subscribe, registerScreenCapture } = useRobotSocket();
  const videoRef = useRef(null);
  const previewVideoRef = useRef(null);
  const streamRef = useRef(null);
  const signatureRef = useRef(null);
  const dragStartRef = useRef(null);
  const [active, setActive] = useState(false);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [cropMode, setCropMode] = useState(false);
  const [selection, setSelection] = useState(null);
  const [draft, setDraft] = useState(null);
  const [surface, setSurface] = useState('');
  const [error, setError] = useState('');
  const [captureStatus, setCaptureStatus] = useState('');

  const stopSharing = useCallback((notify = true) => {
    const stream = streamRef.current;
    streamRef.current = null;
    if (stream) stream.getTracks().forEach((track) => track.stop());
    if (videoRef.current) videoRef.current.srcObject = null;
    if (previewVideoRef.current) previewVideoRef.current.srcObject = null;
    signatureRef.current = null;
    dragStartRef.current = null;
    setActive(false);
    setPreviewOpen(false);
    setCropMode(false);
    setSelection(null);
    setDraft(null);
    setSurface('');
    setCaptureStatus('');
    if (notify) send({ type: 'screen_share', active: false });
  }, [send]);

  useEffect(() => () => stopSharing(false), [stopSharing]);

  useEffect(() => subscribe('power', (enabled) => {
    if (!enabled) stopSharing(false);
  }), [stopSharing, subscribe]);

  const startSharing = useCallback(async () => {
    if (!agentEnabled) return;
    setError('');
    if (!navigator.mediaDevices?.getDisplayMedia) {
      setError('Le partage d’écran n’est pas disponible dans ce navigateur.');
      setPreviewOpen(true);
      return;
    }

    try {
      // Le sélecteur natif laisse toujours l'utilisateur choisir entre les écrans,
      // fenêtres et onglets disponibles. L'audio système reste explicitement exclu.
      const stream = await navigator.mediaDevices.getDisplayMedia({
        video: { frameRate: { ideal: 5, max: 10 } },
        audio: false,
      });
      stopSharing(false);
      streamRef.current = stream;
      const track = stream.getVideoTracks()[0];
      setSurface(track.getSettings().displaySurface || '');
      track.addEventListener('ended', () => stopSharing(true), { once: true });

      setActive(true);
      setPreviewOpen(true);
      setCropMode(false);
      setSelection(null);
      setDraft(null);
      send({ type: 'screen_share', active: true });

      requestAnimationFrame(() => {
        if (!videoRef.current || streamRef.current !== stream) return;
        videoRef.current.srcObject = stream;
        videoRef.current.play().catch(() => {});
        if (previewVideoRef.current) {
          previewVideoRef.current.srcObject = stream;
          previewVideoRef.current.play().catch(() => {});
        }
      });
    } catch (reason) {
      // Annuler le sélecteur natif est une décision normale, pas une panne.
      if (reason?.name !== 'NotAllowedError') {
        setError('Impossible de démarrer le partage d’écran.');
        setPreviewOpen(true);
      }
    }
  }, [agentEnabled, send, stopSharing]);

  const captureSnapshot = useCallback(async ({ force = false } = {}) => {
    const video = videoRef.current;
    if (!agentEnabled || !active || !video || video.readyState < 2 || !video.videoWidth || !video.videoHeight) {
      return null;
    }

    const region = selection || { x: 0, y: 0, width: 1, height: 1 };
    const sx = Math.round(region.x * video.videoWidth);
    const sy = Math.round(region.y * video.videoHeight);
    const sw = Math.max(1, Math.round(region.width * video.videoWidth));
    const sh = Math.max(1, Math.round(region.height * video.videoHeight));

    // Miniature très légère pour ne transmettre automatiquement que les changements
    // visibles. Une question écrite force toujours une capture, même sur écran fixe.
    const sample = document.createElement('canvas');
    sample.width = 32;
    sample.height = 18;
    const sampleContext = sample.getContext('2d', { willReadFrequently: true });
    sampleContext.drawImage(video, sx, sy, sw, sh, 0, 0, sample.width, sample.height);
    const pixels = sampleContext.getImageData(0, 0, sample.width, sample.height).data;
    const signature = new Uint8Array(sample.width * sample.height);
    for (let i = 0, p = 0; i < pixels.length; i += 4, p += 1) {
      signature[p] = Math.round((pixels[i] + pixels[i + 1] + pixels[i + 2]) / 3);
    }

    if (!force && signatureRef.current) {
      let delta = 0;
      for (let i = 0; i < signature.length; i += 1) {
        delta += Math.abs(signature[i] - signatureRef.current[i]);
      }
      if (delta / signature.length < CHANGE_THRESHOLD) return null;
    }
    signatureRef.current = signature;

    const scale = Math.min(1, MAX_FRAME_EDGE / Math.max(sw, sh));
    const width = Math.max(1, Math.round(sw * scale));
    const height = Math.max(1, Math.round(sh * scale));
    const canvas = document.createElement('canvas');
    canvas.width = width;
    canvas.height = height;
    canvas.getContext('2d').drawImage(video, sx, sy, sw, sh, 0, 0, width, height);
    const dataUrl = canvas.toDataURL('image/jpeg', 0.82);

    return {
      type: 'visual_frame',
      source: 'screen',
      mime: 'image/jpeg',
      data: dataUrl.slice(dataUrl.indexOf(',') + 1),
      width,
      height,
      capture: selection ? 'region' : 'surface',
      captured_at: Date.now(),
    };
  }, [active, agentEnabled, selection]);

  useEffect(
    () => registerScreenCapture(active ? captureSnapshot : null),
    [active, captureSnapshot, registerScreenCapture],
  );

  // Les changements d'écran sont échantillonnés à faible fréquence. Cela permet aux
  // questions parlées de disposer d'une image récente sans envoyer une vidéo entière.
  useEffect(() => {
    if (!active) return undefined;
    const timer = setInterval(async () => {
      const frame = await captureSnapshot();
      if (frame) send(frame);
    }, AUTO_CAPTURE_MS);
    return () => clearInterval(timer);
  }, [active, captureSnapshot, send]);

  useEffect(() => {
    if (!previewOpen) return undefined;
    if (previewVideoRef.current && streamRef.current) {
      previewVideoRef.current.srcObject = streamRef.current;
      previewVideoRef.current.play().catch(() => {});
    }
    const onKeyDown = (event) => {
      if (event.key === 'Escape') setPreviewOpen(false);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [previewOpen]);

  function pointerPosition(event) {
    const bounds = event.currentTarget.getBoundingClientRect();
    return {
      x: clamp((event.clientX - bounds.left) / bounds.width),
      y: clamp((event.clientY - bounds.top) / bounds.height),
    };
  }

  function onPointerDown(event) {
    if (!cropMode) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    const start = pointerPosition(event);
    dragStartRef.current = start;
    setDraft({ x: start.x, y: start.y, width: 0, height: 0 });
  }

  function onPointerMove(event) {
    if (!cropMode || !dragStartRef.current) return;
    const point = pointerPosition(event);
    const start = dragStartRef.current;
    setDraft({
      x: Math.min(start.x, point.x),
      y: Math.min(start.y, point.y),
      width: Math.abs(point.x - start.x),
      height: Math.abs(point.y - start.y),
    });
  }

  function onPointerUp(event) {
    if (!cropMode || !dragStartRef.current) return;
    const point = pointerPosition(event);
    const start = dragStartRef.current;
    const next = {
      x: Math.min(start.x, point.x),
      y: Math.min(start.y, point.y),
      width: Math.abs(point.x - start.x),
      height: Math.abs(point.y - start.y),
    };
    dragStartRef.current = null;
    setDraft(null);
    if (next.width >= 0.03 && next.height >= 0.03) {
      signatureRef.current = null;
      setSelection(next);
      setCropMode(false);
    }
  }

  async function sendCaptureNow() {
    const frame = await captureSnapshot({ force: true });
    if (!frame) return;
    send(frame);
    setCaptureStatus('Capture envoyée à MIRA');
    setTimeout(() => setCaptureStatus(''), 1800);
  }

  const shownSelection = draft || selection;

  return (
    <>
      {/* Source de décodage conservée même lorsque l'aperçu est fermé : les captures
          associées aux questions parlées et écrites continuent alors de fonctionner. */}
      <video className="screen-capture-source" ref={videoRef} muted autoPlay playsInline aria-hidden="true" />

      <button
        className={`icon-button ${active ? 'icon-button--sharing' : ''}`}
        type="button"
        disabled={!agentEnabled}
        aria-label={active ? 'Gérer le partage d’écran' : 'Partager l’écran'}
        aria-pressed={active}
        title={active ? `${sourceLabel(surface)} partagé — gérer` : 'Partager un écran, une fenêtre ou un onglet'}
        onClick={() => (active ? setPreviewOpen(true) : startSharing())}
      >
        {active && <span className="sharing-dot" aria-hidden="true"></span>}
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <rect x="3" y="4" width="18" height="13" rx="2" />
          <path d="M8 21h8M12 17v4M9 10l3-3 3 3M12 7v7" />
        </svg>
      </button>

      {previewOpen && (
        <div className="share-dialog-backdrop" role="presentation" onMouseDown={(event) => {
          if (event.target === event.currentTarget) setPreviewOpen(false);
        }}>
          <section className="share-dialog" role="dialog" aria-modal="true" aria-labelledby="share-title">
            <header className="share-dialog__header">
              <div>
                <p className="eyebrow">Contexte visuel</p>
                <h2 id="share-title">{active ? sourceLabel(surface) : 'Partage d’écran'}</h2>
              </div>
              <button className="share-dialog__close" type="button" aria-label="Fermer l’aperçu" onClick={() => setPreviewOpen(false)}>
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18" /></svg>
              </button>
            </header>

            {error ? (
              <div className="share-dialog__error">
                <p>{error}</p>
                <button type="button" onClick={() => { setPreviewOpen(false); startSharing(); }}>Réessayer</button>
              </div>
            ) : (
              <>
                <div
                  className={`share-preview ${cropMode ? 'share-preview--selecting' : ''}`}
                  onPointerDown={onPointerDown}
                  onPointerMove={onPointerMove}
                  onPointerUp={onPointerUp}
                  onPointerCancel={() => { dragStartRef.current = null; setDraft(null); }}
                >
                  <video ref={previewVideoRef} muted autoPlay playsInline aria-label="Aperçu de la surface partagée" />
                  {shownSelection && (
                    <div
                      className="share-selection"
                      style={{
                        left: `${shownSelection.x * 100}%`,
                        top: `${shownSelection.y * 100}%`,
                        width: `${shownSelection.width * 100}%`,
                        height: `${shownSelection.height * 100}%`,
                      }}
                    />
                  )}
                  {cropMode && <p className="share-preview__hint">Glissez pour délimiter la zone visible par MIRA</p>}
                </div>

                <div className="share-scope" aria-label="Zone transmise à MIRA">
                  <button
                    type="button"
                    className={!selection && !cropMode ? 'share-scope__active' : ''}
                    onClick={() => {
                      signatureRef.current = null;
                      setSelection(null);
                      setCropMode(false);
                    }}
                  >
                    Toute la surface
                  </button>
                  <button
                    type="button"
                    className={selection || cropMode ? 'share-scope__active' : ''}
                    onClick={() => setCropMode(true)}
                  >
                    Sélectionner une zone
                  </button>
                </div>

                <p className="share-dialog__note">
                  Le navigateur partage la surface choisie ; seule la zone encadrée est envoyée à MIRA.
                  Aucun son ni enregistrement sur disque.
                </p>

                <footer className="share-dialog__footer">
                  <span role="status">{captureStatus || (selection ? 'Zone personnalisée active' : 'Surface complète active')}</span>
                  <div>
                    <button className="share-button share-button--danger" type="button" onClick={() => stopSharing(true)}>
                      Arrêter
                    </button>
                    <button className="share-button share-button--primary" type="button" onClick={sendCaptureNow}>
                      Capturer maintenant
                    </button>
                  </div>
                </footer>
              </>
            )}
          </section>
        </div>
      )}
    </>
  );
}
