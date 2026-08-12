'use client';

import { useRef, useState } from 'react';
import { useRobotSocket } from '@/lib/robotSocket';
import ChatStream from './ChatStream';

// Un texte non vide envoyé sur /robot/system/interrupt court-circuite le micro et est
// traité comme une vraie instruction par orchestrator_node (voir on_interrupt) : ces
// boutons déclenchent un aller-retour réel STT-court-circuité → cognition → TTS, pas une
// réponse écrite en dur dans l'UI.
const QUICK_PROMPTS = [
  {
    label: 'Heure',
    prompt: 'Quelle heure est-il ?',
    icon: <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></svg>,
  },
  {
    label: 'Blague',
    prompt: 'Raconte-moi une blague.',
    icon: <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="M8 14s1.5 2 4 2 4-2 4-2M9 9h.01M15 9h.01" /></svg>,
  },
  {
    label: 'Qui es-tu',
    prompt: 'Qui es-tu ?',
    icon: <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="8" r="4" /><path d="M4 21a8 8 0 0 1 16 0" /></svg>,
  },
  {
    label: 'Mémoire',
    prompt: 'Que sais-tu de moi ?',
    icon: <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3a7 7 0 0 0-4 12.7V19h8v-3.3A7 7 0 0 0 12 3Z" /><path d="M9 22h6" /></svg>,
  },
];

export default function QuickActions() {
  const { connStatus, agentEnabled, send, emit } = useRobotSocket();
  const [text, setText] = useState('');
  const textareaRef = useRef(null);
  const connected = connStatus === 'connecté';
  const available = connected && agentEnabled;

  function submit(prompt) {
    if (!available) return;
    send({ type: 'interrupt', text: prompt });
    // Affichage immédiat dans le fil, sans attendre l'écho du serveur : la bulle
    // apparaît dès la frappe validée plutôt qu'après l'aller-retour WebSocket, et
    // elle s'affiche même si l'écho se perd. ChatStream dédoublonne.
    emit('user_text', prompt);
  }

  function onSubmit(event) {
    event.preventDefault();
    const value = text.trim();
    if (!value) return;
    submit(value);
    setText('');
    textareaRef.current?.style.removeProperty('height');
  }

  function onTextChange(event) {
    const textarea = event.currentTarget;
    setText(textarea.value);
    textarea.style.height = 'auto';
    textarea.style.height = `${Math.min(textarea.scrollHeight, 132)}px`;
  }

  // La soumission implicite (touche Entrée) d'un formulaire peut être avalée selon le
  // contexte ; on la déclenche explicitement pour que le champ marche toujours.
  function onKeyDown(event) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      onSubmit(event);
    }
  }

  return (
    <aside className="sidebar sidebar--right" aria-label="Actions et conversation">
      <section className="quick-actions" style={{ padding: '25px 20px 0' }}>
        <p className="eyebrow">Actions rapides</p>
        <div className="quick-actions__grid" style={{ marginTop: 12 }}>
          {QUICK_PROMPTS.map(({ label, prompt, icon }) => (
            <button
              key={label}
              type="button"
              disabled={!available}
              onClick={() => submit(prompt)}
            >
              {icon}
              <span>{label}</span>
            </button>
          ))}
        </div>
      </section>

      <ChatStream />

      <section className="chat-composer-section">
        <form className="interrupt-form" onSubmit={onSubmit}>
          <textarea
            ref={textareaRef}
            value={text}
            onChange={onTextChange}
            onKeyDown={onKeyDown}
            placeholder="Écrivez à Mira…"
            aria-label="Message à Mira"
            autoComplete="off"
            rows={1}
            disabled={!available}
          />
          <div className="interrupt-form__footer">
            <span className="interrupt-form__hint">
              {available
                ? 'Maj + Entrée pour revenir à la ligne'
                : connected ? 'Démarrez l’agent pour écrire' : 'Connexion au robot…'}
            </span>
            <button
              className="interrupt-form__submit"
              type="submit"
              aria-label="Envoyer le message"
              title="Envoyer le message"
              disabled={!available || !text.trim()}
            >
              <svg viewBox="0 0 24 24" aria-hidden="true">
                <path d="M12 19V5M6.5 10.5 12 5l5.5 5.5" />
              </svg>
            </button>
          </div>
        </form>
      </section>
    </aside>
  );
}
