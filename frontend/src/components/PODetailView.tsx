import { useEffect, useState } from 'react';
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Clock,
  ExternalLink,
  FileText,
  Plus,
  Save,
  Send,
  ShieldAlert,
  ThumbsDown,
  ThumbsUp,
  Trash2,
} from 'lucide-react';
import { api, ApiError } from '../api';
import type { LineItem, PODetail, User } from '../types';
import { ExtractionBadge, StatusBadge, formatINR, formatTimestamp } from './StatusBadge';

interface PODetailViewProps {
  poId: string;
  initialDetail?: PODetail;
  user: User;
  onBack: () => void;
}

function shouldShowValidation(detail: PODetail): boolean {
  if (detail.extraction_method !== 'manual') return true;
  if (detail.status !== 'DRAFT') return true;
  if (detail.action_history.some((h) => h.action === 'EDITED')) return true;
  if (
    detail.po_number ||
    detail.po_date ||
    detail.vendor_name ||
    detail.document_total ||
    detail.line_items.length > 0
  ) {
    return true;
  }
  return false;
}

export function PODetailView({ poId, initialDetail, user, onBack }: PODetailViewProps) {
  const [po, setPo] = useState<PODetail | null>(initialDetail ?? null);
  const [loading, setLoading] = useState(!initialDetail);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [showPdfPreview, setShowPdfPreview] = useState(false);
  const [validationTriggered, setValidationTriggered] = useState<boolean>(() =>
    initialDetail ? shouldShowValidation(initialDetail) : false,
  );

  // Editable form state
  const [poNumber, setPoNumber] = useState('');
  const [poDate, setPoDate] = useState('');
  const [vendorName, setVendorName] = useState('');
  const [documentTotal, setDocumentTotal] = useState('');
  const [lineItems, setLineItems] = useState<LineItem[]>([]);

  // Rejection modal/box
  const [rejectOpen, setRejectOpen] = useState(false);
  const [rejectReason, setRejectReason] = useState('');

  function syncForm(detail: PODetail, forceShowValidation = false) {
    setPo(detail);
    setValidationTriggered(forceShowValidation || shouldShowValidation(detail));
    setPoNumber(detail.po_number ?? '');
    setPoDate(detail.po_date ?? '');
    setVendorName(detail.vendor_name ?? '');
    setDocumentTotal(detail.document_total ?? '');
    setLineItems(
      detail.line_items.map((li) => ({
        ...li,
        sku: li.sku ?? '',
        description: li.description ?? '',
        quantity: li.quantity ?? '0',
        unit_price: li.unit_price ?? '0.00',
        line_total: li.line_total ?? '0.00',
      })),
    );
  }

  async function refresh() {
    setLoading(true);
    setError(null);
    setValidationTriggered(false);
    try {
      const detail = await api.getPO(poId);
      syncForm(detail);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to load purchase order.');
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    if (initialDetail && initialDetail.id === poId) {
      syncForm(initialDetail);
      setLoading(false);
    } else {
      refresh();
    }
  }, [poId]);

  if (loading) {
    return <div className="p-10 text-center text-sm text-slate-500">Loading purchase order...</div>;
  }

  if (!po) {
    return (
      <div className="max-w-3xl mx-auto p-6">
        <button onClick={onBack} className="inline-flex items-center gap-1.5 text-sm text-slate-700 hover:underline mb-4 cursor-pointer">
          <ArrowLeft className="h-4 w-4" /> Back to list
        </button>
        <div className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-800">
          {error || 'Purchase order unavailable.'}
        </div>
      </div>
    );
  }

  const isOwner = po.created_by === user.id;
  const isApprover = user.roles.includes('APPROVER');
  const canEdit = isOwner && (po.status === 'DRAFT' || po.status === 'REJECTED');
  const canDiscard = isOwner && po.status === 'DRAFT';
  const canDecide = isApprover && !isOwner && po.status === 'SUBMITTED';
  const latestRejection =
    po.status === 'REJECTED'
      ? [...po.action_history].reverse().find((h) => h.action === 'REJECTED')
      : undefined;

  const visibleIssues = validationTriggered
    ? po.validation.issues.filter((issue) => {
        if (issue.code === 'REQUIRED_PO_NUMBER' && poNumber.trim()) return false;
        if (issue.code === 'REQUIRED_PO_DATE' && poDate.trim()) return false;
        if (issue.code === 'REQUIRED_VENDOR' && vendorName.trim()) return false;
        if (issue.code === 'REQUIRED_TOTAL' && documentTotal.trim()) return false;
        return true;
      })
    : [];
  const issueFields = new Set(visibleIssues.map((i) => i.field));

  function updateLine(idx: number, patch: Partial<LineItem>) {
    setLineItems((prev) =>
      prev.map((item, i) => {
        if (i !== idx) return item;
        const next = { ...item, ...patch };
        if ('quantity' in patch || 'unit_price' in patch) {
          const q = Number(String(next.quantity).replace(/,/g, ''));
          const p = Number(String(next.unit_price).replace(/,/g, ''));
          if (!Number.isNaN(q) && !Number.isNaN(p) && !('line_total' in patch)) {
            next.line_total = (q * p).toFixed(2);
          }
        }
        return next;
      }),
    );
  }

  function addRow() {
    setLineItems((prev) => [
      ...prev,
      { sku: '', description: '', quantity: '1', unit_price: '0.00', line_total: '0.00' },
    ]);
  }

  function removeRow(idx: number) {
    setLineItems((prev) => prev.filter((_, i) => i !== idx));
  }

  async function saveChanges(): Promise<PODetail | null> {
    if (!po) return null;
    setValidationTriggered(true);
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const updated = await api.updatePO(po.id, {
        po_number: poNumber.trim() || null,
        po_date: poDate.trim() || null,
        vendor_name: vendorName.trim() || null,
        document_total: documentTotal.trim() || null,
        line_items: lineItems.map((li) => ({
          sku: li.sku,
          description: li.description,
          quantity: String(li.quantity),
          unit_price: String(li.unit_price),
          line_total: String(li.line_total),
        })),
      });
      syncForm(updated, true);
      setNotice('Draft saved and server checks refreshed.');
      return updated;
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Failed to save changes.');
      return null;
    } finally {
      setBusy(false);
    }
  }

  async function handleSubmitPO() {
    if (!po) return;
    setValidationTriggered(true);
    setError(null);
    setNotice(null);
    const saved = await saveChanges();
    if (!saved) return;
    setBusy(true);
    try {
      const submitted = await api.submitPO(saved.id);
      syncForm(submitted, true);
      setNotice('PO submitted for Finance approval.');
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError('Could not submit PO.');
      }
    } finally {
      setBusy(false);
    }
  }

  async function handleApprove() {
    if (!po) return;
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const approved = await api.approvePO(po.id);
      syncForm(approved);
      setNotice('PO approved successfully.');
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not approve PO.');
    } finally {
      setBusy(false);
    }
  }

  async function handleReject(e: React.FormEvent) {
    e.preventDefault();
    if (!po) return;
    if (!rejectReason.trim()) {
      setError('Please enter a clear rejection reason.');
      return;
    }
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const rejected = await api.rejectPO(po.id, rejectReason.trim());
      syncForm(rejected);
      setRejectOpen(false);
      setRejectReason('');
      setNotice('PO rejected and returned to creator.');
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not reject PO.');
    } finally {
      setBusy(false);
    }
  }

  async function handleDiscardDraft() {
    if (!po) return;
    if (!window.confirm('Discard this draft PO? This removes the draft and its uploaded PDF.')) {
      return;
    }
    setError(null);
    setBusy(true);
    try {
      await api.deletePO(po.id);
      onBack();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not discard draft.');
      setBusy(false);
    }
  }

  return (
    <div className="min-h-screen bg-slate-50 pb-12">
      <header className="bg-slate-900 text-white border-b border-slate-800">
        <div className="max-w-6xl mx-auto px-4 sm:px-6 py-3.5 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <button
              onClick={onBack}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 hover:bg-slate-700 px-3 py-1.5 text-xs font-medium cursor-pointer"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              Back
            </button>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-base font-bold font-mono">
                  {po.po_number || 'Draft PO (Unnumbered)'}
                </h1>
                <StatusBadge status={po.status} />
                <ExtractionBadge method={po.extraction_method} />
              </div>
              <p className="text-xs text-slate-300 mt-0.5">
                Creator: <span className="font-mono">{po.creator_username}</span> • Display Date: {po.po_date_display || '—'}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {po.has_pdf && (
              <>
                <button
                  onClick={() => setShowPdfPreview((v) => !v)}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 hover:bg-slate-700 px-3 py-1.5 text-xs font-medium cursor-pointer"
                >
                  <FileText className="h-3.5 w-3.5" />
                  {showPdfPreview ? 'Hide PDF' : 'Preview PDF'}
                </button>
                <a
                  href={`/api/pos/${po.id}/pdf`}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1.5 rounded-lg bg-amber-500 hover:bg-amber-400 text-slate-950 px-3 py-1.5 text-xs font-semibold"
                >
                  <ExternalLink className="h-3.5 w-3.5" />
                  Open Original PDF
                </a>
              </>
            )}
          </div>
        </div>
      </header>

      <main className="max-w-6xl mx-auto px-4 sm:px-6 py-6 space-y-5">
        {error && (
          <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800 flex items-center gap-2">
            <AlertTriangle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {notice && (
          <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800 flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            <span>{notice}</span>
          </div>
        )}

        {latestRejection && (
          <div className="rounded-xl border border-rose-300 bg-rose-50 px-4 py-3 text-sm text-rose-900 flex items-start gap-2.5">
            <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5 text-rose-600" />
            <div>
              <div className="font-bold">
                Rejected by <span className="font-mono">{latestRejection.actor_username}</span> on{' '}
                {formatTimestamp(latestRejection.created_at)}
              </div>
              <div className="mt-0.5">
                Reason: {latestRejection.remark || 'No reason provided.'}
              </div>
            </div>
          </div>
        )}

        {po.extraction_notes && (
          <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900 flex items-start gap-2.5">
            <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5 text-amber-600" />
            <div>
              <span className="font-semibold">Extraction note: </span>
              {po.extraction_notes}
            </div>
          </div>
        )}

        {isApprover && isOwner && po.status === 'SUBMITTED' && (
          <div className="rounded-xl border border-indigo-200 bg-indigo-50 px-4 py-3 text-sm text-indigo-900 flex items-center gap-2">
            <ShieldAlert className="h-4 w-4 shrink-0 text-indigo-600" />
            <span>
              Control rule: You created this PO, so another Approver must approve or reject it.
            </span>
          </div>
        )}

        {showPdfPreview && po.has_pdf && (
          <section className="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
            <div className="px-4 py-2.5 bg-slate-100 border-b border-slate-200 text-xs font-semibold text-slate-700 flex justify-between">
              <span>Original Uploaded PDF: {po.pdf_filename}</span>
              <span>{po.pdf_size_bytes ? `${(po.pdf_size_bytes / 1024).toFixed(1)} KB` : ''}</span>
            </div>
            <iframe
              src={`/api/pos/${po.id}/pdf`}
              title="Original PO PDF"
              className="w-full h-[460px] border-0"
            />
            <div className="px-4 py-2 bg-slate-50 border-t border-slate-200 text-[11px] text-slate-500">
              If your browser blocks embedded PDF previews, click &ldquo;Open Original PDF&rdquo; above.
            </div>
          </section>
        )}

        <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
          {/* Left 2 cols: Form + Line items */}
          <div className="lg:col-span-2 space-y-5">
            <section className="bg-white rounded-2xl border border-slate-200 shadow-sm p-5">
              <div className="flex items-center justify-between mb-4">
                <h2 className="text-base font-bold text-slate-900">Purchase Order Header</h2>
                {!canEdit && (
                  <span className="text-xs text-slate-500 font-medium">
                    Read-only ({po.status === 'APPROVED' ? 'Final' : po.status === 'SUBMITTED' ? 'Locked while submitted' : 'Creator only'})
                  </span>
                )}
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div>
                  <label className="block text-xs font-semibold uppercase tracking-wider text-slate-600 mb-1">
                    PO Number *
                  </label>
                  <input
                    type="text"
                    disabled={!canEdit}
                    value={poNumber}
                    onChange={(e) => setPoNumber(e.target.value)}
                    placeholder="e.g. PO-2026-001"
                    className={`w-full rounded-lg border px-3 py-2 text-sm font-mono ${
                      issueFields.has('po_number')
                        ? 'border-rose-500 bg-rose-50/50 focus:ring-rose-500'
                        : 'border-slate-300 focus:ring-amber-500'
                    } disabled:bg-slate-100 disabled:text-slate-600`}
                  />
                </div>

                <div>
                  <label className="block text-xs font-semibold uppercase tracking-wider text-slate-600 mb-1">
                    PO Date (stored ISO, shown DD-MM-YYYY) *
                  </label>
                  <div className="flex items-center gap-2">
                    <input
                      type="date"
                      disabled={!canEdit}
                      value={poDate}
                      onChange={(e) => setPoDate(e.target.value)}
                      className={`w-full rounded-lg border px-3 py-2 text-sm ${
                        issueFields.has('po_date')
                          ? 'border-rose-500 bg-rose-50/50'
                          : 'border-slate-300'
                      } disabled:bg-slate-100 disabled:text-slate-600`}
                    />
                    <span className="text-xs font-mono text-slate-500 whitespace-nowrap">
                      {poDate ? poDate.split('-').reverse().join('-') : '—'}
                    </span>
                  </div>
                </div>

                <div>
                  <label className="block text-xs font-semibold uppercase tracking-wider text-slate-600 mb-1">
                    Vendor Name *
                  </label>
                  <input
                    type="text"
                    disabled={!canEdit}
                    value={vendorName}
                    onChange={(e) => setVendorName(e.target.value)}
                    placeholder="e.g. ABC Industries"
                    className={`w-full rounded-lg border px-3 py-2 text-sm ${
                      issueFields.has('vendor_name')
                        ? 'border-rose-500 bg-rose-50/50'
                        : 'border-slate-300'
                    } disabled:bg-slate-100 disabled:text-slate-600`}
                  />
                </div>

                <div>
                  <label className="block text-xs font-semibold uppercase tracking-wider text-slate-600 mb-1">
                    Document PO Total (₹) *
                  </label>
                  <input
                    type="text"
                    disabled={!canEdit}
                    value={documentTotal}
                    onChange={(e) => setDocumentTotal(e.target.value)}
                    placeholder="e.g. 124500.00"
                    className={`w-full rounded-lg border px-3 py-2 text-sm font-mono ${
                      issueFields.has('document_total')
                        ? 'border-rose-500 bg-rose-50/50'
                        : 'border-slate-300'
                    } disabled:bg-slate-100 disabled:text-slate-600`}
                  />
                </div>
              </div>
            </section>

            {/* Line Items Table */}
            <section className="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
              <div className="px-5 py-3.5 border-b border-slate-200 flex items-center justify-between">
                <div>
                  <h2 className="text-base font-bold text-slate-900">Line Items</h2>
                  <p className="text-xs text-slate-500">
                    Sum of lines: <span className="font-semibold text-slate-800">{formatINR(po.validation.calculated_total)}</span> • Document total:{' '}
                    <span className="font-semibold text-slate-800">{formatINR(po.validation.document_total)}</span>
                  </p>
                </div>
                {canEdit && (
                  <button
                    type="button"
                    onClick={addRow}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white hover:bg-slate-50 px-3 py-1.5 text-xs font-semibold text-slate-700 cursor-pointer"
                  >
                    <Plus className="h-3.5 w-3.5" /> Add Row
                  </button>
                )}
              </div>

              {lineItems.length === 0 ? (
                validationTriggered ? (
                  <div className="p-6 text-center text-sm text-amber-800 bg-amber-50/60">
                    Line items not checked — add at least one line item before submitting.
                  </div>
                ) : (
                  <div className="p-6 text-center text-sm text-slate-500 bg-slate-50/60">
                    No line items added yet. Click &ldquo;Add Row&rdquo; to enter line items.
                  </div>
                )
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-50 text-slate-500 uppercase border-b border-slate-200">
                      <tr>
                        <th className="px-3 py-2.5">SKU</th>
                        <th className="px-3 py-2.5">Description</th>
                        <th className="px-3 py-2.5 text-right">Qty</th>
                        <th className="px-3 py-2.5 text-right">Unit Price (₹)</th>
                        <th className="px-3 py-2.5 text-right">Line Total (₹)</th>
                        {canEdit && <th className="px-3 py-2.5"></th>}
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {lineItems.map((li, idx) => {
                        const rowError =
                          issueFields.has(`line_items[${idx}]`) ||
                          issueFields.has(`line_items[${idx}].line_total`);
                        return (
                          <tr key={idx} className={rowError ? 'bg-rose-50/60' : ''}>
                            <td className="px-2 py-2">
                              <input
                                type="text"
                                disabled={!canEdit}
                                value={li.sku}
                                onChange={(e) => updateLine(idx, { sku: e.target.value })}
                                className="w-24 rounded border border-slate-300 px-2 py-1 font-mono disabled:bg-slate-100"
                              />
                            </td>
                            <td className="px-2 py-2">
                              <input
                                type="text"
                                disabled={!canEdit}
                                value={li.description}
                                onChange={(e) => updateLine(idx, { description: e.target.value })}
                                className="w-full min-w-[180px] rounded border border-slate-300 px-2 py-1 disabled:bg-slate-100"
                              />
                            </td>
                            <td className="px-2 py-2">
                              <input
                                type="text"
                                disabled={!canEdit}
                                value={li.quantity}
                                onChange={(e) => updateLine(idx, { quantity: e.target.value })}
                                className="w-20 rounded border border-slate-300 px-2 py-1 text-right font-mono disabled:bg-slate-100"
                              />
                            </td>
                            <td className="px-2 py-2">
                              <input
                                type="text"
                                disabled={!canEdit}
                                value={li.unit_price}
                                onChange={(e) => updateLine(idx, { unit_price: e.target.value })}
                                className="w-24 rounded border border-slate-300 px-2 py-1 text-right font-mono disabled:bg-slate-100"
                              />
                            </td>
                            <td className="px-2 py-2">
                              <input
                                type="text"
                                disabled={!canEdit}
                                value={li.line_total}
                                onChange={(e) => updateLine(idx, { line_total: e.target.value })}
                                className={`w-28 rounded border px-2 py-1 text-right font-mono disabled:bg-slate-100 ${
                                  rowError ? 'border-rose-500' : 'border-slate-300'
                                }`}
                              />
                            </td>
                            {canEdit && (
                              <td className="px-2 py-2 text-right">
                                <button
                                  type="button"
                                  onClick={() => removeRow(idx)}
                                  className="text-slate-400 hover:text-rose-600 p-1 cursor-pointer"
                                  title="Remove row"
                                >
                                  <Trash2 className="h-4 w-4" />
                                </button>
                              </td>
                            )}
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}

              {/* Creator / Approver Action Bar */}
              {(canEdit || canDecide) && (
                <div className="px-5 py-4 bg-slate-50 border-t border-slate-200 flex flex-wrap items-center justify-between gap-3">
                  {canEdit && (
                    <div className="flex flex-wrap items-center gap-2.5">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={saveChanges}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white hover:bg-slate-100 text-slate-800 font-semibold px-4 py-2 text-sm transition cursor-pointer"
                      >
                        <Save className="h-4 w-4" />
                        Save &amp; Recheck
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={handleSubmitPO}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 hover:bg-slate-800 text-white font-semibold px-4 py-2 text-sm transition disabled:opacity-60 cursor-pointer"
                      >
                        <Send className="h-4 w-4" />
                        {po.status === 'REJECTED' ? 'Fix & Resubmit PO' : 'Submit for Approval'}
                      </button>
                      {canDiscard && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={handleDiscardDraft}
                          className="inline-flex items-center gap-1.5 rounded-lg border border-rose-200 bg-white hover:bg-rose-50 text-rose-700 font-medium px-3 py-2 text-sm transition disabled:opacity-60 cursor-pointer"
                        >
                          <Trash2 className="h-4 w-4" />
                          Discard Draft
                        </button>
                      )}
                    </div>
                  )}

                  {canDecide && (
                    <div className="flex flex-wrap items-center gap-2.5 w-full justify-end">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => setRejectOpen((v) => !v)}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-rose-300 bg-rose-50 hover:bg-rose-100 text-rose-800 font-semibold px-4 py-2 text-sm transition cursor-pointer"
                      >
                        <ThumbsDown className="h-4 w-4" />
                        Reject with Reason
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={handleApprove}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-semibold px-4 py-2 text-sm transition cursor-pointer"
                      >
                        <ThumbsUp className="h-4 w-4" />
                        Approve PO
                      </button>
                    </div>
                  )}
                </div>
              )}

              {rejectOpen && canDecide && (
                <form onSubmit={handleReject} className="px-5 py-4 bg-rose-50 border-t border-rose-200 space-y-3">
                  <label className="block text-xs font-semibold uppercase text-rose-900">
                    Rejection Reason (required — visible to creator &amp; audit)
                  </label>
                  <textarea
                    required
                    rows={2}
                    value={rejectReason}
                    onChange={(e) => setRejectReason(e.target.value)}
                    placeholder="e.g. Unit price does not match approved vendor rate card."
                    className="w-full rounded-lg border border-rose-300 bg-white px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-rose-500"
                  />
                  <div className="flex items-center justify-end gap-2">
                    <button
                      type="button"
                      onClick={() => setRejectOpen(false)}
                      className="px-3 py-1.5 text-xs font-medium text-slate-600 hover:text-slate-900 cursor-pointer"
                    >
                      Cancel
                    </button>
                    <button
                      type="submit"
                      disabled={busy}
                      className="rounded-lg bg-rose-600 hover:bg-rose-700 text-white font-semibold px-4 py-1.5 text-xs cursor-pointer"
                    >
                      Confirm Rejection
                    </button>
                  </div>
                </form>
              )}
            </section>
          </div>

          {/* Right column: Server Checks + Append-only Action History */}
          <div className="space-y-5">
            <section className="bg-white rounded-2xl border border-slate-200 shadow-sm p-5">
              <h2 className="text-sm font-bold uppercase tracking-wider text-slate-700 mb-3">
                Server Validation Checks
              </h2>
              {!validationTriggered ? (
                <p className="text-xs text-slate-500 leading-relaxed">
                  Fill in the PO details and click <span className="font-semibold text-slate-700">Save &amp; Recheck</span> or{' '}
                  <span className="font-semibold text-slate-700">Submit for Approval</span> to run server validation checks.
                </p>
              ) : (
                <>
                  <div className="space-y-2 text-xs">
                    <CheckRow
                      label="Required fields present"
                      ok={
                        po.validation.required_fields_ok ||
                        !visibleIssues.some(
                          (i) =>
                            i.code === 'REQUIRED_PO_NUMBER' ||
                            i.code === 'REQUIRED_PO_DATE' ||
                            i.code === 'REQUIRED_VENDOR' ||
                            i.code === 'REQUIRED_TOTAL' ||
                            i.code === 'INVALID_TOTAL',
                        )
                      }
                    />
                    <CheckRow label="Positive numbers" ok={po.validation.numbers_valid} />
                    <CheckRow label="Line maths (qty × price = line)" ok={po.validation.line_maths_ok} />
                    <CheckRow
                      label={
                        po.validation.line_items_checked
                          ? 'PO total matches line sum (±₹1)'
                          : 'Line items not checked'
                      }
                      ok={po.validation.line_items_checked && po.validation.po_maths_ok}
                    />
                    <CheckRow label="Unique PO number" ok={po.validation.no_duplicate_po_number} />
                  </div>

                  {visibleIssues.length > 0 && (
                    <div className="mt-4 pt-3 border-t border-slate-200 space-y-2">
                      {visibleIssues.map((issue, idx) => (
                        <div
                          key={idx}
                          className={`rounded-lg border px-3 py-2 text-xs ${
                            issue.severity === 'warning'
                              ? 'bg-amber-50 border-amber-200 text-amber-900'
                              : 'bg-rose-50 border-rose-200 text-rose-800'
                          }`}
                        >
                          {issue.message}
                        </div>
                      ))}
                    </div>
                  )}
                </>
              )}
            </section>

            <section className="bg-white rounded-2xl border border-slate-200 shadow-sm p-5">
              <h2 className="text-sm font-bold uppercase tracking-wider text-slate-700 mb-3 flex items-center gap-1.5">
                <Clock className="h-4 w-4 text-slate-500" />
                Action History (Append-Only)
              </h2>
              {po.action_history.length === 0 ? (
                <p className="text-xs text-slate-500">No actions recorded yet.</p>
              ) : (
                <ol className="space-y-3 border-l-2 border-slate-200 pl-3.5">
                  {po.action_history.map((h) => (
                    <li key={h.id} className="relative text-xs">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-bold text-slate-900">{h.action}</span>
                        <span className="text-[11px] text-slate-400">{formatTimestamp(h.created_at)}</span>
                      </div>
                      <div className="text-slate-600 mt-0.5">
                        by <span className="font-mono font-semibold">{h.actor_username}</span>
                        {h.from_status ? ` (${h.from_status} → ${h.to_status})` : ` (${h.to_status})`}
                      </div>
                      {h.remark && (
                        <div className="mt-1 rounded bg-slate-50 border border-slate-200 px-2.5 py-1.5 text-slate-700">
                          {h.remark}
                        </div>
                      )}
                    </li>
                  ))}
                </ol>
              )}
            </section>
          </div>
        </div>
      </main>
    </div>
  );
}

function CheckRow({ label, ok }: { label: string; ok: boolean }) {
  return (
    <div className="flex items-center justify-between py-1">
      <span className="text-slate-700">{label}</span>
      {ok ? (
        <span className="inline-flex items-center gap-1 font-semibold text-emerald-700">
          <CheckCircle2 className="h-3.5 w-3.5" /> Pass
        </span>
      ) : (
        <span className="inline-flex items-center gap-1 font-semibold text-rose-700">
          <AlertTriangle className="h-3.5 w-3.5" /> Fail
        </span>
      )}
    </div>
  );
}
