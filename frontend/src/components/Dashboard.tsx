import { useEffect, useRef, useState } from 'react';
import {
  AlertCircle,
  CheckCircle2,
  FilePlus2,
  FileUp,
  LogOut,
  RefreshCw,
  ShieldCheck,
} from 'lucide-react';
import { api, ApiError } from '../api';
import type { PODetail, POListItem, User } from '../types';
import { ExtractionBadge, StatusBadge, formatINR, formatTimestamp } from './StatusBadge';

interface DashboardProps {
  user: User;
  onOpenPO: (poId: string, initialDetail?: PODetail) => void;
  onLogout: () => void;
}

export function Dashboard({ user, onOpenPO, onLogout }: DashboardProps) {
  const isCreator = user.roles.includes('CREATOR');
  const isApprover = user.roles.includes('APPROVER');

  const defaultTab: 'mine' | 'queue' | 'all' =
    isApprover && !isCreator ? 'queue' : isCreator && isApprover ? 'all' : 'mine';

  const [tab, setTab] = useState<'all' | 'mine' | 'queue'>(defaultTab);
  const [pos, setPos] = useState<POListItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [dbHealthy, setDbHealthy] = useState<boolean | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  async function loadPOs(activeTab = tab) {
    setLoading(true);
    setError(null);
    try {
      const data = await api.listPOs(activeTab);
      setPos(data);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to load purchase orders.');
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadPOs(tab);
    api
      .health()
      .then((res) => setDbHealthy(res.status === 'ok'))
      .catch(() => setDbHealthy(false));
  }, [tab]);

  async function handleFileUpload(file: File | undefined) {
    if (!file) return;
    setError(null);
    if (file.size > 5 * 1024 * 1024) {
      setError('PDF exceeds the 5 MB upload limit.');
      return;
    }
    setUploading(true);
    try {
      const detail = await api.uploadPDF(file);
      onOpenPO(detail.id, detail);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to upload PDF.');
    } finally {
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  }

  async function handleCreateManual() {
    setError(null);
    try {
      const detail = await api.createManualPO({
        po_number: null,
        po_date: null,
        vendor_name: null,
        document_total: null,
        line_items: [],
      });
      onOpenPO(detail.id, detail);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not create manual draft.');
    }
  }

  const submittedCount = pos.filter((p) => p.status === 'SUBMITTED').length;

  return (
    <div className="min-h-screen bg-slate-50">
      <header className="bg-slate-900 text-white border-b border-slate-800">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 py-3.5 flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-base sm:text-lg font-bold tracking-tight">PEP Brands PO Portal</h1>
            <p className="text-xs text-slate-300">mCaffeine &amp; HYPHEN • Server-Enforced PO Workflow</p>
          </div>
          <div className="flex items-center gap-3">
            {dbHealthy !== null && (
              <span
                className={`hidden sm:inline-flex items-center gap-1.5 text-xs px-2.5 py-1 rounded-full border ${
                  dbHealthy
                    ? 'bg-emerald-950/60 border-emerald-700 text-emerald-300'
                    : 'bg-rose-950/60 border-rose-700 text-rose-300'
                }`}
              >
                <span className={`h-2 w-2 rounded-full ${dbHealthy ? 'bg-emerald-400' : 'bg-rose-400'}`} />
                {dbHealthy ? 'System Online' : 'DB Degraded'}
              </span>
            )}
            <div className="text-right">
              <div className="text-xs font-semibold">{user.full_name}</div>
              <div className="flex items-center justify-end gap-1 mt-0.5">
                {user.roles.map((r) => (
                  <span
                    key={r}
                    className="text-[10px] font-bold uppercase tracking-wider px-1.5 py-0.5 rounded bg-amber-500/20 text-amber-300 border border-amber-500/30"
                  >
                    {r}
                  </span>
                ))}
              </div>
            </div>
            <button
              onClick={onLogout}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 hover:bg-slate-700 px-3 py-1.5 text-xs font-medium transition cursor-pointer"
            >
              <LogOut className="h-3.5 w-3.5" />
              Sign out
            </button>
          </div>
        </div>
      </header>

      <main className="max-w-6xl mx-auto px-4 sm:px-6 py-6 space-y-6">
        {error && (
          <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800 flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {isCreator && (
          <section className="bg-white rounded-2xl border border-slate-200 shadow-sm p-5">
            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
              <div>
                <h2 className="text-base font-bold text-slate-900">Upload a Purchase Order PDF</h2>
                <p className="text-sm text-slate-600 mt-0.5">
                  Reads digital PDFs (and attempts OCR on scans/garbled text), runs line-item math &amp; duplicate checks, and saves a Draft for review.
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2.5 shrink-0">
                <input
                  ref={fileInputRef}
                  type="file"
                  accept="application/pdf,.pdf"
                  className="hidden"
                  onChange={(e) => handleFileUpload(e.target.files?.[0])}
                />
                <button
                  onClick={() => fileInputRef.current?.click()}
                  disabled={uploading}
                  className="inline-flex items-center gap-2 rounded-lg bg-amber-500 hover:bg-amber-400 text-slate-950 font-semibold px-4 py-2 text-sm shadow-sm transition disabled:opacity-60 cursor-pointer"
                >
                  <FileUp className="h-4 w-4" />
                  {uploading ? 'Reading PDF...' : 'Upload PO PDF (Max 5 MB)'}
                </button>
                <button
                  onClick={handleCreateManual}
                  className="inline-flex items-center gap-2 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 text-slate-700 font-medium px-3.5 py-2 text-sm transition cursor-pointer"
                >
                  <FilePlus2 className="h-4 w-4" />
                  New Manual PO
                </button>
              </div>
            </div>
          </section>
        )}

        <section className="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
          <div className="px-5 py-3.5 border-b border-slate-200 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              {isCreator && (
                <button
                  onClick={() => setTab('mine')}
                  className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition cursor-pointer ${
                    tab === 'mine'
                      ? 'bg-slate-900 text-white'
                      : 'text-slate-600 hover:bg-slate-100'
                  }`}
                >
                  My POs
                </button>
              )}
              {isApprover && (
                <button
                  onClick={() => setTab('queue')}
                  className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition flex items-center gap-1.5 cursor-pointer ${
                    tab === 'queue'
                      ? 'bg-slate-900 text-white'
                      : 'text-slate-600 hover:bg-slate-100'
                  }`}
                >
                  <ShieldCheck className="h-3.5 w-3.5" />
                  Approval Queue
                </button>
              )}
              {isApprover && (
                <button
                  onClick={() => setTab('all')}
                  className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition cursor-pointer ${
                    tab === 'all'
                      ? 'bg-slate-900 text-white'
                      : 'text-slate-600 hover:bg-slate-100'
                  }`}
                >
                  All Visible POs
                </button>
              )}
            </div>

            <div className="flex items-center gap-3 text-xs text-slate-500">
              {isApprover && tab === 'queue' && (
                <span>{submittedCount} awaiting Finance decision</span>
              )}
              <button
                onClick={() => loadPOs(tab)}
                className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2.5 py-1 hover:bg-slate-50 text-slate-700 cursor-pointer"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                Refresh
              </button>
            </div>
          </div>

          {loading ? (
            <div className="p-10 text-center text-sm text-slate-500">Loading purchase orders...</div>
          ) : pos.length === 0 ? (
            <div className="p-10 text-center text-sm text-slate-500">
              No purchase orders found in this view.
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="bg-slate-50 text-xs uppercase tracking-wider text-slate-500 border-b border-slate-200">
                  <tr>
                    <th className="px-4 py-3 font-semibold">PO Number</th>
                    <th className="px-4 py-3 font-semibold">PO Date</th>
                    <th className="px-4 py-3 font-semibold">Vendor</th>
                    <th className="px-4 py-3 font-semibold text-right">Total</th>
                    <th className="px-4 py-3 font-semibold">Maths</th>
                    <th className="px-4 py-3 font-semibold">Source</th>
                    <th className="px-4 py-3 font-semibold">Creator</th>
                    <th className="px-4 py-3 font-semibold">Status</th>
                    <th className="px-4 py-3 font-semibold">Updated</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {pos.map((po) => (
                    <tr
                      key={po.id}
                      onClick={() => onOpenPO(po.id)}
                      className="hover:bg-amber-50/40 cursor-pointer transition"
                    >
                      <td className="px-4 py-3 font-mono font-semibold text-slate-900">
                        {po.po_number || <span className="text-rose-600 italic">Needs PO #</span>}
                      </td>
                      <td className="px-4 py-3 text-slate-700">{po.po_date_display || '—'}</td>
                      <td className="px-4 py-3 text-slate-800 max-w-[200px] truncate">
                        {po.vendor_name || '—'}
                      </td>
                      <td className="px-4 py-3 text-right font-medium text-slate-900 tabular-nums">
                        {formatINR(po.document_total)}
                      </td>
                      <td className="px-4 py-3">
                        {po.totals_match ? (
                          <span className="inline-flex items-center gap-1 text-xs text-emerald-700 font-medium">
                            <CheckCircle2 className="h-3.5 w-3.5" /> Match
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1 text-xs text-rose-700 font-medium">
                            <AlertCircle className="h-3.5 w-3.5" /> Check
                          </span>
                        )}
                      </td>
                      <td className="px-4 py-3">
                        <ExtractionBadge method={po.extraction_method} />
                      </td>
                      <td className="px-4 py-3 text-xs text-slate-600 font-mono">
                        {po.creator_username}
                        {po.created_by === user.id && ' (you)'}
                      </td>
                      <td className="px-4 py-3">
                        <StatusBadge status={po.status} />
                      </td>
                      <td className="px-4 py-3 text-xs text-slate-500">
                        {formatTimestamp(po.updated_at)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </main>
    </div>
  );
}
