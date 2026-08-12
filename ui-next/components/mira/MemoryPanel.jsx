'use client';

import { useCallback, useEffect, useState } from 'react';
import { useRobotSocket } from '@/lib/robotSocket';

// Un épisode est écrit par memory_vault.write_episode sous la forme
// "**<locuteur>** : <texte>\n\n**robot** : <texte>" : on le redécoupe en tours pour
// pouvoir rejouer la conversation dans le fil de droite.
const TURN_RE = /\*\*(.+?)\*\*\s*:\s*([\s\S]*?)(?=\n\n\*\*|$)/g;

export function parseEpisode(text) {
  const turns = [];
  for (const match of (text || '').matchAll(TURN_RE)) {
    const speaker = match[1].trim().toLowerCase();
    const content = match[2].trim();
    if (!content) continue;
    turns.push({ role: speaker === 'robot' ? 'assistant' : 'user', text: content });
  }
  return turns;
}

function episodeTitle(text) {
  const turns = parseEpisode(text);
  const first = turns.find((t) => t.role === 'user') || turns[0];
  return first ? first.text : 'Conversation';
}

function formatDate(name, date) {
  // Le nom de fichier d'un épisode est un horodatage "AAAA-MM-JJ-HHMMSS".
  const match = /^(\d{4})-(\d{2})-(\d{2})-(\d{2})(\d{2})/.exec(name || '');
  if (match) {
    const [, y, mo, d, h, mi] = match;
    const dt = new Date(Number(y), Number(mo) - 1, Number(d), Number(h), Number(mi));
    const today = new Date();
    const sameDay = dt.toDateString() === today.toDateString();
    return sameDay
      ? `aujourd’hui · ${h}:${mi}`
      : `${dt.toLocaleDateString('fr-FR', { day: 'numeric', month: 'short' })} · ${h}:${mi}`;
  }
  return date || '';
}

export default function MemoryPanel({ view }) {
  const { connStatus, subscribe, send, emit } = useRobotSocket();
  const connected = connStatus === 'connecté';
  const [result, setResult] = useState({ kind: null, items: null });
  const [activeName, setActiveName] = useState(null);
  const kind = view === 'memoire' ? 'faits' : 'episode';
  const items = result.kind === kind ? result.items : null;

  const refresh = useCallback(() => {
    if (!connected) return;
    send({ type: 'memory_browse', kind, limit: 12 });
  }, [connected, kind, send]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  useEffect(() => subscribe('memory_browse_result', (detail) => {
    if (detail.kind !== kind) return;
    setResult({ kind, items: detail.items || [] });
  }), [subscribe, kind]);

  useEffect(() => subscribe('memory_delete_result', () => refresh()), [subscribe, refresh]);

  function open(item) {
    setActiveName(item.name);
    emit('load_conversation', {
      name: item.name,
      turns: parseEpisode(item.text),
      label: formatDate(item.name, item.date),
    });
  }

  function remove(event, name) {
    event.stopPropagation();
    send({ type: 'memory_delete', name });
    if (activeName === name) setActiveName(null);
  }

  return (
    <section className="recent">
      <div className="section-heading">
        <p className="eyebrow">{view === 'memoire' ? 'Faits retenus' : 'Conversations'}</p>
        <button className="text-button" type="button" onClick={refresh} disabled={!connected}>
          Actualiser
        </button>
      </div>

      {items === null && <p className="memory-empty">Chargement…</p>}
      {items !== null && items.length === 0 && (
        <p className="memory-empty">
          {view === 'memoire' ? 'Aucun fait retenu pour l’instant.' : 'Aucune conversation enregistrée.'}
        </p>
      )}
      <div className='sider-content'>

      {view === 'memoire'
        ? items?.map((item) => (
            <div className="memory-item" key={item.name}>
              <div>
                <span className="memory-item__text">{(item.text || '').replace(/\*\*/g, '')}</span>
                <span className="memory-item__date">{item.kind} · {item.date}</span>
              </div>
              <button
                className="memory-item__delete"
                type="button"
                aria-label={`Oublier « ${(item.text || '').slice(0, 40)} »`}
                onClick={(e) => remove(e, item.name)}
              >
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18" /></svg>
              </button>
            </div>
          ))
        : items?.map((item) => {
            const count = parseEpisode(item.text).filter((t) => t.role === 'user').length;
            return (
              <div
                className={`conversation-card ${activeName === item.name ? 'is-active' : ''}`}
                key={item.name}
                role="button"
                tabIndex={0}
                onClick={() => open(item)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(item); }
                }}
              >
                <span className="conversation-card__icon" aria-hidden="true">
                  <svg viewBox="0 0 24 24">
                    <path d="M21 15a4 4 0 0 1-4 4H8l-5 3V7a4 4 0 0 1 4-4h10a4 4 0 0 1 4 4Z" />
                  </svg>
                </span>
                <span className="conversation-card__body">
                  <strong>{episodeTitle(item.text)}</strong>
                  <small>
                    {formatDate(item.name, item.date)} · {count} message{count > 1 ? 's' : ''}
                  </small>
                </span>
                <button
                  className="memory-item__delete"
                  type="button"
                  aria-label={`Supprimer la conversation « ${episodeTitle(item.text).slice(0, 40)} »`}
                  onClick={(e) => remove(e, item.name)}
                >
                  <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18" /></svg>
                </button>
              </div>
            );
          })}
      </div>
    </section>
  );
}
