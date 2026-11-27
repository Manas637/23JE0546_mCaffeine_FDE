export function formatINR(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === '') return '—';
  const num = typeof value === 'string' ? Number(value) : value;
  if (Number.isNaN(num)) return String(value);
  return new Intl.NumberFormat('en-IN', {
    style: 'currency',
    currency: 'INR',
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(num);
}

export function formatTimestamp(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const dd = String(d.getDate()).padStart(2, '0');
  const mm = String(d.getMonth() + 1).padStart(2, '0');
  const yyyy = d.getFullYear();
  const hh = String(d.getHours()).padStart(2, '0');
  const min = String(d.getMinutes()).padStart(2, '0');
  return `${dd}-${mm}-${yyyy} ${hh}:${min}`;
}

export function StatusBadge({ status }: { status: string }) {
  const styles: Record<string, string> = {
    DRAFT: 'bg-slate-100 text-slate-700 border-slate-300',
    SUBMITTED: 'bg-amber-50 text-amber-800 border-amber-300',
    APPROVED: 'bg-emerald-50 text-emerald-800 border-emerald-300',
    REJECTED: 'bg-rose-50 text-rose-800 border-rose-300',
  };
  return (
    <span
      className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-semibold ${styles[status] || styles.DRAFT}`}
    >
      {status}
    </span>
  );
}

export function ExtractionBadge({ method }: { method: string }) {
  const labels: Record<string, { label: string; cls: string }> = {
    text_layer: { label: 'Digital Text Layer', cls: 'bg-sky-50 text-sky-700 border-sky-200' },
    ocr: { label: 'OCR Scan/Image', cls: 'bg-violet-50 text-violet-700 border-violet-200' },
    manual: { label: 'Manual Entry', cls: 'bg-stone-100 text-stone-700 border-stone-300' },
  };
  const cfg = labels[method] || { label: method, cls: 'bg-slate-100 text-slate-700 border-slate-200' };
  return (
    <span className={`inline-flex items-center rounded border px-2 py-0.5 text-xs font-medium ${cfg.cls}`}>
      {cfg.label}
    </span>
  );
}
