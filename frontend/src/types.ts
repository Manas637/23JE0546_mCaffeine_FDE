export interface User {
  id: string;
  username: string;
  email: string;
  full_name: string;
  roles: string[];
}

export interface LoginResponse {
  user: User;
  access_token: string;
  token_type: string;
}

export interface LineItem {
  id?: string;
  line_order?: number;
  sku: string;
  description: string;
  quantity: string;
  unit_price: string;
  line_total: string;
  unit_price_paise?: number;
  line_total_paise?: number;
  line_math_ok?: boolean;
  expected_line_total_paise?: number;
}

export interface CheckIssue {
  field: string;
  code: string;
  message: string;
  severity: 'error' | 'warning';
}

export interface ValidationSummary {
  can_submit: boolean;
  required_fields_ok: boolean;
  numbers_valid: boolean;
  line_maths_ok: boolean;
  po_maths_ok: boolean;
  line_items_checked: boolean;
  no_duplicate_po_number: boolean;
  calculated_total_paise: number;
  calculated_total: string;
  document_total_paise: number | null;
  document_total: string | null;
  totals_match: boolean;
  issues: CheckIssue[];
}

export interface ActionHistoryItem {
  id: string;
  actor_id: string;
  actor_username: string;
  action: string;
  from_status: string | null;
  to_status: string;
  remark: string | null;
  created_at: string;
}

export interface POListItem {
  id: string;
  po_number: string | null;
  po_date: string | null;
  po_date_display: string | null;
  vendor_name: string | null;
  document_total_paise: number | null;
  document_total: string | null;
  calculated_total_paise: number;
  calculated_total: string;
  totals_match: boolean;
  extraction_method: 'text_layer' | 'ocr' | 'manual' | string;
  status: 'DRAFT' | 'SUBMITTED' | 'APPROVED' | 'REJECTED';
  created_by: string;
  creator_username: string;
  pdf_filename: string | null;
  created_at: string;
  updated_at: string;
}

export interface PODetail extends POListItem {
  extraction_notes: string | null;
  pdf_size_bytes: number | null;
  has_pdf: boolean;
  line_items: LineItem[];
  action_history: ActionHistoryItem[];
  validation: ValidationSummary;
}
