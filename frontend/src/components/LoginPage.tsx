import { useState } from 'react';
import { FileCheck2, Lock, UserCheck } from 'lucide-react';
import { api, ApiError } from '../api';
import type { User } from '../types';

const DEMO_USERS = [
  { username: 'creator1', password: 'Creator1@2026', role: 'Creator (Ops Executive 1)' },
  { username: 'creator2', password: 'Creator2@2026', role: 'Creator (Ops Executive 2)' },
  { username: 'approver1', password: 'Approver1@2026', role: 'Approver (Finance Manager)' },
  { username: 'lead1', password: 'Lead1@2026', role: 'Creator + Approver (Lead)' },
];

export function LoginPage({ onLoggedIn }: { onLoggedIn: (user: User) => void }) {
  const [identifier, setIdentifier] = useState('');
  const [password, setPassword] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const res = await api.login(identifier.trim(), password);
      onLoggedIn(res.user);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Unable to sign in.');
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="min-h-screen bg-gradient-to-br from-slate-100 via-amber-50/40 to-slate-100 flex items-center justify-center p-4">
      <div className="w-full max-w-md bg-white rounded-2xl shadow-lg border border-slate-200 overflow-hidden">
        <div className="bg-slate-900 text-white px-6 py-5">
          <div className="flex items-center gap-2.5">
            <div className="h-9 w-9 rounded-lg bg-amber-500 text-slate-950 flex items-center justify-center font-bold">
              <FileCheck2 className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-lg font-bold tracking-tight">PEP Brands PO Portal</h1>
              <p className="text-xs text-slate-300">mCaffeine &amp; HYPHEN • Purchase Order Approval</p>
            </div>
          </div>
        </div>

        <form onSubmit={handleSubmit} className="p-6 space-y-4">
          {error && (
            <div className="rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700">
              {error}
            </div>
          )}

          <div>
            <label className="block text-sm font-medium text-slate-700 mb-1">
              Username or Email
            </label>
            <input
              type="text"
              required
              value={identifier}
              onChange={(e) => setIdentifier(e.target.value)}
              placeholder="e.g. creator1 or approver1"
              className="w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-amber-500 focus:border-amber-500"
            />
          </div>

          <div>
            <label className="block text-sm font-medium text-slate-700 mb-1">Password</label>
            <input
              type="password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="••••••••"
              className="w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-amber-500 focus:border-amber-500"
            />
          </div>

          <button
            type="submit"
            disabled={loading}
            className="w-full flex items-center justify-center gap-2 rounded-lg bg-slate-900 hover:bg-slate-800 text-white font-semibold py-2.5 text-sm transition disabled:opacity-60 cursor-pointer"
          >
            <Lock className="h-4 w-4" />
            {loading ? 'Signing in...' : 'Sign In'}
          </button>

          <div className="pt-3 border-t border-slate-200">
            <p className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-2 flex items-center gap-1.5">
              <UserCheck className="h-3.5 w-3.5" /> Test Accounts (Click to Fill)
            </p>
            <div className="grid grid-cols-1 gap-1.5">
              {DEMO_USERS.map((u) => (
                <button
                  key={u.username}
                  type="button"
                  onClick={() => {
                    setIdentifier(u.username);
                    setPassword(u.password);
                    setError(null);
                  }}
                  className="text-left px-3 py-1.5 rounded-md border border-slate-200 hover:border-amber-400 hover:bg-amber-50/50 transition flex items-center justify-between text-xs cursor-pointer"
                >
                  <span className="font-mono font-semibold text-slate-800">{u.username}</span>
                  <span className="text-slate-500">{u.role}</span>
                </button>
              ))}
            </div>
          </div>
        </form>
      </div>
    </div>
  );
}
