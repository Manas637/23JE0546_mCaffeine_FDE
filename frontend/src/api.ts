import type { LoginResponse, PODetail, POListItem, User } from './types';

export class ApiError extends Error {
  status: number;
  issues?: Array<{ field: string; code: string; message: string; severity: string }>;

  constructor(
    message: string,
    status: number,
    issues?: Array<{ field: string; code: string; message: string; severity: string }>,
  ) {
    super(message);
    this.status = status;
    this.issues = issues;
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(path, {
    ...init,
    credentials: 'include',
    headers: {
      ...(init.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
      ...(init.headers || {}),
    },
  });

  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    let issues: ApiError['issues'];
    try {
      const data = await res.json();
      if (typeof data?.detail === 'string') {
        msg = data.detail;
      } else if (data?.detail && typeof data.detail === 'object') {
        msg = data.detail.message || msg;
        issues = data.detail.issues;
      }
    } catch {
      // ignore non-json error body
    }
    throw new ApiError(msg, res.status, issues);
  }

  return res.json() as Promise<T>;
}

export const api = {
  login: (identifier: string, password: string) =>
    request<LoginResponse>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ identifier, password }),
    }),

  logout: () =>
    request<{ message: string }>('/api/auth/logout', { method: 'POST' }),

  me: () => request<User>('/api/auth/me'),

  listPOs: (scope: 'all' | 'mine' | 'queue' = 'all') =>
    request<POListItem[]>(`/api/pos?scope=${scope}`),

  getPO: (id: string) => request<PODetail>(`/api/pos/${id}`),

  uploadPDF: (file: File) => {
    const form = new FormData();
    form.append('file', file);
    return request<PODetail>('/api/pos/upload', {
      method: 'POST',
      body: form,
    });
  },

  createManualPO: (payload: {
    po_number: string | null;
    po_date: string | null;
    vendor_name: string | null;
    document_total: string | null;
    line_items: Array<{
      sku: string;
      description: string;
      quantity: string;
      unit_price: string;
      line_total: string;
    }>;
  }) =>
    request<PODetail>('/api/pos', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  updatePO: (
    id: string,
    payload: {
      po_number: string | null;
      po_date: string | null;
      vendor_name: string | null;
      document_total: string | null;
      line_items: Array<{
        sku: string;
        description: string;
        quantity: string;
        unit_price: string;
        line_total: string;
      }>;
    },
  ) =>
    request<PODetail>(`/api/pos/${id}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  submitPO: (id: string) =>
    request<PODetail>(`/api/pos/${id}/submit`, { method: 'POST' }),

  approvePO: (id: string) =>
    request<PODetail>(`/api/pos/${id}/approve`, { method: 'POST' }),

  rejectPO: (id: string, reason: string) =>
    request<PODetail>(`/api/pos/${id}/reject`, {
      method: 'POST',
      body: JSON.stringify({ reason }),
    }),

  deletePO: (id: string) =>
    request<{ message: string }>(`/api/pos/${id}`, { method: 'DELETE' }),

  health: () => request<{ status: string; database: string }>('/health'),
};
