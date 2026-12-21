import { useCallback, useEffect, useState } from 'react';
import { api } from './api';
import NewIdea from './components/NewIdea';
import SessionView from './components/SessionView';
import Sidebar from './components/Sidebar';
import './App.css';

function App() {
  const [sessions, setSessions] = useState([]);
  const [configs, setConfigs] = useState([]);
  const [usage, setUsage] = useState(null);
  const [currentId, setCurrentId] = useState(() => window.location.hash.slice(1) || null);
  const [error, setError] = useState(null);

  const refresh = useCallback(async () => {
    try {
      const [list, u] = await Promise.all([api.sessions(), api.usage()]);
      setSessions(list);
      setUsage(u);
      setError(null);
    } catch (e) {
      setError(`Cannot reach the backend (${e.message}). Is it running on port 8001?`);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- async fetch: state is set only after await
    refresh();
    api.configs().then(setConfigs).catch((e) => setError(e.message));
    const t = setInterval(refresh, 15000);
    return () => clearInterval(t);
  }, [refresh]);

  useEffect(() => {
    window.location.hash = currentId || '';
  }, [currentId]);

  return (
    <div className="app">
      <Sidebar sessions={sessions} currentId={currentId} onSelect={setCurrentId} onNew={() => setCurrentId(null)} usage={usage} />
      <main className="main">
        {error && <div className="error banner">{error}</div>}
        {currentId ? (
          <SessionView key={currentId} sessionId={currentId} onChanged={refresh} />
        ) : (
          <NewIdea
            configs={configs.filter((c) => !c.error)}
            onCreated={(id) => {
              setCurrentId(id);
              refresh();
            }}
          />
        )}
      </main>
    </div>
  );
}

export default App;
