'use client';

import { useSyncExternalStore } from 'react';
import { RobotSocketProvider, useRobotSocket } from '@/lib/robotSocket';
import TopBar from '@/components/mira/TopBar';
import Sidebar from '@/components/mira/Sidebar';
import VoiceStage from '@/components/mira/VoiceStage';
import QuickActions from '@/components/mira/QuickActions';

const WS_PORT = Number(process.env.NEXT_PUBLIC_ROBOT_WS_PORT || 8765);
const WS_TOKEN = process.env.NEXT_PUBLIC_ROBOT_WS_TOKEN || '';

// window.location.hostname ne change jamais après le montage : abonnement no-op.
const subscribeNever = () => () => {};
const getServerWsUrl = () => '';
const getClientWsUrl = () => {
  const base = `ws://${window.location.hostname || 'localhost'}:${WS_PORT}`;
  return WS_TOKEN ? `${base}/?token=${encodeURIComponent(WS_TOKEN)}` : base;
};

function MiraShell() {
  const { systemState, agentEnabled, muted, connStatus } = useRobotSocket();
  const displayState = connStatus !== 'connecté'
    ? 'error'
    : agentEnabled ? systemState : 'stopped';

  return (
    <div
      className="mira"
      data-state={displayState}
      data-enabled={agentEnabled}
      data-muted={muted}
    >
      <div className="ambient ambient--one" aria-hidden="true"></div>
      <div className="ambient ambient--two" aria-hidden="true"></div>

      <div className="app-shell">
        <TopBar />
        <main className="workspace">
          <Sidebar />
          <VoiceStage />
          <QuickActions />
        </main>
      </div>
    </div>
  );
}

export default function Page() {
  // `useSyncExternalStore` renvoie `getServerWsUrl()` ('') pour le rendu serveur ET le
  // premier rendu client (garantissant qu'ils soient identiques), puis bascule sur
  // `getClientWsUrl()` juste après — évite un mismatch d'hydratation (voir mémoire du
  // projet : une div-diff serveur/client sur cette URL avait déjà causé un double
  // montage du moteur d'avatar précédent).
  const wsUrl = useSyncExternalStore(subscribeNever, getClientWsUrl, getServerWsUrl);

  return (
    <RobotSocketProvider wsUrl={wsUrl}>
      <MiraShell />
    </RobotSocketProvider>
  );
}
