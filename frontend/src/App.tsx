import { useEffect, useState } from 'react';
import { api } from './api';
import { Dashboard } from './components/Dashboard';
import { LoginPage } from './components/LoginPage';
import { PODetailView } from './components/PODetailView';
import type { PODetail, User } from './types';

function readPoIdFromHash(): string | null {
  const match = window.location.hash.match(/^#\/pos\/([^/]+)$/);
  return match ? decodeURIComponent(match[1]) : null;
}

export function App() {
  const [user, setUser] = useState<User | null>(null);
  const [checkingSession, setCheckingSession] = useState(true);
  const [selectedPoId, setSelectedPoId] = useState<string | null>(() => readPoIdFromHash());
  const [initialDetail, setInitialDetail] = useState<PODetail | undefined>(undefined);

  useEffect(() => {
    api
      .me()
      .then((u) => setUser(u))
      .catch(() => setUser(null))
      .finally(() => setCheckingSession(false));
  }, []);

  useEffect(() => {
    function onHashChange() {
      const nextId = readPoIdFromHash();
      setSelectedPoId(nextId);
      if (!nextId) {
        setInitialDetail(undefined);
      }
    }
    window.addEventListener('hashchange', onHashChange);
    return () => window.removeEventListener('hashchange', onHashChange);
  }, []);

  async function handleLogout() {
    try {
      await api.logout();
    } catch {
      // ignore
    }
    setUser(null);
    setSelectedPoId(null);
    setInitialDetail(undefined);
    window.location.hash = '';
  }

  if (checkingSession) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-slate-50 text-sm text-slate-500">
        Checking session...
      </div>
    );
  }

  if (!user) {
    return <LoginPage onLoggedIn={(u) => setUser(u)} />;
  }

  if (selectedPoId) {
    return (
      <PODetailView
        poId={selectedPoId}
        initialDetail={initialDetail}
        user={user}
        onBack={() => {
          setSelectedPoId(null);
          setInitialDetail(undefined);
          window.location.hash = '';
        }}
      />
    );
  }

  return (
    <Dashboard
      user={user}
      onOpenPO={(id, detail) => {
        setInitialDetail(detail);
        setSelectedPoId(id);
        window.location.hash = `#/pos/${encodeURIComponent(id)}`;
      }}
      onLogout={handleLogout}
    />
  );
}

export default App;
