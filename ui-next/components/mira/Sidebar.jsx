'use client';

import { useEffect, useState } from 'react';
import MemoryPanel from './MemoryPanel';

function greeting(hour) {
  if (hour < 5) return 'Bonsoir.';
  if (hour < 12) return 'Bonjour.';
  if (hour < 18) return 'Bon après-midi.';
  return 'Bonsoir.';
}

// Horloge réelle (pas une date figée) : mise à jour chaque minute, suffisant pour
// l'affichage jour/heure de ce panneau.
function useNow() {
  const [now, setNow] = useState(null);
  useEffect(() => {
    const initial = setTimeout(() => setNow(new Date()), 0);
    const id = setInterval(() => setNow(new Date()), 30_000);
    return () => {
      clearTimeout(initial);
      clearInterval(id);
    };
  }, []);
  return now;
}

const NAV = [
  {
    id: 'assistant',
    label: 'Assistant',
    icon: (
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path d="M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3Z" />
        <path d="M19 11v1a7 7 0 0 1-14 0v-1M12 19v3M8 22h8" />
      </svg>
    ),
  },
  {
    id: 'memoire',
    label: 'Mémoire',
    icon: (
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path d="M12 3a7 7 0 0 0-4 12.7V19h8v-3.3A7 7 0 0 0 12 3Z" />
        <path d="M9 22h6M9 16h6" />
      </svg>
    ),
  },
];

export default function Sidebar() {
  const now = useNow();
  const [view, setView] = useState('assistant');

  const dateLabel = now
    ? now.toLocaleDateString('fr-FR', { weekday: 'long', day: 'numeric', month: 'long' })
    : '';
  const timeLabel = now
    ? now.toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' })
    : '';

  return (
    <aside className="sidebar sidebar--left" aria-label="Navigation et mémoire">
      <section className="sidebar-section">
        <p className="eyebrow">Aujourd’hui</p>
        <h1>{now ? greeting(now.getHours()) : ''}</h1>
        <p className="date-line">
          {dateLabel}
          {timeLabel && <span>·</span>}
          {timeLabel}
        </p>
      </section>

      <nav className="primary-nav" aria-label="Navigation principale">
        {NAV.map((item) => (
          <button
            key={item.id}
            className={`nav-item ${view === item.id ? 'nav-item--active' : ''}`}
            type="button"
            aria-current={view === item.id ? 'page' : undefined}
            onClick={() => setView(item.id)}
          >
            {item.icon}
            <span>{item.label}</span>
            {view === item.id && <span className="nav-item__indicator" aria-hidden="true"></span>}
          </button>
        ))}
      </nav>

      {/* .sider-content : zone défilante du panneau (la liste peut être longue, le
          reste du sider doit rester en place) — voir mira.css. */}
      <div className="sider-content">
        <MemoryPanel view={view} />
      </div>

      <div className="privacy-note">
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <rect x="4" y="10" width="16" height="11" rx="3" />
          <path d="M8 10V7a4 4 0 0 1 8 0v3" />
        </svg>
        <div>
          <strong>Traitement local</strong>
          <span>Reconnaissance vocale et synthèse sur cette machine</span>
        </div>
      </div>
    </aside>
  );
}
