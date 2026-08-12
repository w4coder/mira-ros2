'use client';

import { useEffect, useRef, useState } from 'react';
import { useRobotSocket } from '@/lib/robotSocket';

let turnId = 0;

export default function ChatStream() {
  const { systemState, transcript, subscribe } = useRobotSocket();
  const [turns, setTurns] = useState([]);
  const [streaming, setStreaming] = useState('');
  const [archived, setArchived] = useState(null); // conversation passée ouverte depuis la mémoire
  const lastTranscript = useRef('');
  const lastResponse = useRef('');
  const listRef = useRef(null);
  // Miroir de `streaming`, lisible depuis un effet sans le mettre en dépendance.
  const streamingRef = useRef('');

  function addTurn(role, text, tools = []) {
    setTurns((prev) => {
      // Le même message peut arriver deux fois : une fois en local (affichage
      // immédiat à l'envoi) et une fois par l'écho du serveur. On ignore le doublon
      // immédiat plutôt que de choisir une seule source, pour que la bulle s'affiche
      // même si l'un des deux chemins manque.
      const last = prev[prev.length - 1];
      if (last && last.role === role && last.text === text) return prev;
      return [...prev, { id: ++turnId, role, text, tools }];
    });
  }

  // Clic sur une conversation archivée (panneau Mémoire) : on affiche ses tours à la
  // place du direct, jusqu'à ce que l'utilisateur revienne au direct ou que le robot
  // reprenne la parole.
  useEffect(() => subscribe('load_conversation', (detail) => {
    setArchived(detail);
  }), [subscribe]);

  // Instruction TAPÉE : elle ne passe pas par le micro, donc aucun `transcript` n'est
  // publié — c'est l'écho de ui_bridge_node qui la fait apparaître dans le fil.
  useEffect(() => subscribe('user_text', (text) => {
    const value = (text || '').trim();
    if (!value) return;
    lastTranscript.current = value;
    setArchived(null);
    addTurn('user', value);
  }), [subscribe]);

  // Réponse en cours de génération : bulle vivante, remplacée par le tour définitif
  // dès que l'Intent final arrive.
  useEffect(() => subscribe('partial', (text) => {
    streamingRef.current = text || '';
    setStreaming(text || '');
  }), [subscribe]);

  // Un tour utilisateur PARLÉ = un nouveau /robot/audio/transcript non vide.
  useEffect(() => {
    const text = transcript.trim();
    if (!text || text === lastTranscript.current) return;
    lastTranscript.current = text;
    addTurn('user', text);
  }, [transcript]);

  // Réponse définitive (/robot/cognition/intent) : elle clôt le streaming en cours et
  // conserve avec le tour la trace des outils réellement exécutés par l'agent.
  useEffect(() => subscribe('intent', (detail) => {
    const text = (detail?.text || '').trim();
    if (!text || text === lastResponse.current) return;
    lastResponse.current = text;
    streamingRef.current = '';
    setStreaming('');
    addTurn('assistant', text, Array.isArray(detail?.tools) ? detail.tools : []);
  }), [subscribe]);

  // Le robot reprend la parole : on quitte automatiquement la consultation d'archive
  // pour ne pas masquer ce qui se dit en direct.
  useEffect(() => subscribe('state', (state) => {
    if (state === 'listening' || state === 'thinking') setArchived(null);
  }), [subscribe]);

  // Tour avorté (préemption, génération coupée) : aucune réponse finale n'arrivera,
  // donc la bulle en cours de streaming resterait affichée indéfiniment. On la fige
  // comme tour incomplet plutôt que de laisser un curseur clignoter pour toujours.
  // Le texte est lu dans une ref, jamais dans un updater de state : un effet de bord
  // à l'intérieur d'un updater est rejoué par React en StrictMode et créerait un
  // tour en double.
  useEffect(() => {
    if (systemState !== 'idle') return;
    const pending = streamingRef.current;
    if (!pending) return;
    streamingRef.current = '';
    setStreaming('');
    addTurn('assistant', pending);
  }, [systemState]);

  useEffect(() => {
    const el = listRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [turns, streaming, archived]);

  const shown = archived
    ? archived.turns.map((t, i) => ({ ...t, id: `a${i}` }))
    : turns;
  // Points d'attente seulement tant que rien n'est encore arrivé : dès le premier
  // fragment, c'est le texte qui fait patienter.
  const showPending = !archived && !streaming
    && (systemState === 'listening' || systemState === 'thinking');

  return (
    <section className="chat-stream-wrap" aria-label="Fil de conversation">
      <div className="section-heading">
        <p className="eyebrow">{archived ? `Archive · ${archived.label}` : 'Conversation'}</p>
        {archived ? (
          <button className="text-button" type="button" onClick={() => setArchived(null)}>
            Revenir au direct
          </button>
        ) : turns.length > 0 && (
          <button className="text-button" type="button" onClick={() => setTurns([])}>Effacer</button>
        )}
      </div>
      <div className="chat-stream" ref={listRef}>
        {shown.length === 0 && !streaming && (
          <p className="memory-empty">Le fil de la conversation s’affichera ici.</p>
        )}
        {shown.map((turn) => (
          <div key={turn.id} className={`chat-turn chat-turn--${turn.role}`}>
            <div className="chat-turn__content">
              <div className="chat-bubble">
                {turn.text}
              </div>
              {turn.role === 'assistant' && turn.tools?.length > 0 && (
                <ul className="chat-tools" aria-label="Outils utilisés">
                  {turn.tools.map((tool, index) => (
                    <li className="chat-tool" key={`${tool.name}-${index}`}>
                      <ToolIcon name={tool.name} />
                      <span className="chat-tool__copy">
                        <span className="chat-tool__label">{tool.label || tool.name}</span>
                        {tool.summary && (
                          <span className="chat-tool__summary">{tool.summary}</span>
                        )}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        ))}
        {!archived && streaming && (
          <div className="chat-turn chat-turn--assistant">
            <div className="chat-bubble chat-bubble--streaming">
              {streaming}
              <span className="chat-caret" aria-hidden="true"></span>
            </div>
          </div>
        )}
        {showPending && (
          <div className={`chat-turn chat-turn--${systemState === 'listening' ? 'user' : 'assistant'}`}>
            <div className="chat-bubble chat-bubble--pending">
              <span className="chat-dot"></span><span className="chat-dot"></span><span className="chat-dot"></span>
            </div>
          </div>
        )}
      </div>
    </section>
  );
}

function ToolIcon({ name }) {
  if (name === 'rechercher_historique') {
    return (
      <svg className="chat-tool__icon" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M12 8v4l2.7 1.6M4.9 6.2A8 8 0 1 1 4 16M4 6v4h4" />
      </svg>
    );
  }
  if (name === 'oublier_memoire') {
    return (
      <svg className="chat-tool__icon" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M4 7h16M9 7V4h6v3m-8 0 1 13h8l1-13M10 11v5m4-5v5" />
      </svg>
    );
  }
  return (
    <svg className="chat-tool__icon" viewBox="0 0 24 24" aria-hidden="true">
      <path d="M12 5.5A4.5 4.5 0 1 0 12 14.5 4.5 4.5 0 0 0 12 5.5ZM12 3v2.5M12 14.5V21M7.4 7.4 5.6 5.6m11 1.8 1.8-1.8M7.5 12H4m16 0h-3.5M9 18h6" />
    </svg>
  );
}
