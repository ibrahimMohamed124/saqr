// Deployment-invariant upload limits; kept in sync with api/app/core/config.py.
export const MAX_BATCH_INVOICES = 20;
export const MAX_UPLOAD_FILE_BYTES = 20 * 1024 * 1024;
export const MAX_UPLOAD_REQUEST_FILE_BYTES = 20 * 1024 * 1024;
export const MAX_UPLOAD_PAGES = 30;
// Private canonical page response ceiling; separate from the upload request budget.
export const MAX_INVOICE_PAGE_BYTES = 20 * 1024 * 1024;
export const invoiceStatuses = ["UPLOADED", "EXTRACTING", "VALIDATING", "CHECKING_RULES", "INVESTIGATING", "READY", "NEEDS_MANUAL_REVIEW", "FAILED"] as const;
export type InvoiceStatus = typeof invoiceStatuses[number];
export const batchStatuses = ["CREATED", "PROCESSING", "COMPLETED", "COMPLETED_WITH_REVIEW", "FAILED"] as const;
export type BatchStatus = typeof batchStatuses[number];
export type Locale = "en" | "ar";
export type RiskLevel = "HIGH" | "MEDIUM" | "CLEAR";
export type ClientInput = { display_name: string; contact_name?: string | null; contact_whatsapp?: string | null; contact_email?: string | null };
export type Client = ClientInput & { id: string };
export type InvoiceSummary = { id: string; invoice_number: string | null; status: InvoiceStatus; risk_level: RiskLevel | null; input_vat_fils: number | null; retryable?: boolean };
export type Batch = { id: string; client_id?: string; status: BatchStatus; currency: "AED"; progress: { total: number; ready: number; manual_review: number; failed: number }; vat_at_risk_fils: number; vat_at_risk_unquantified_invoice_count?: number; invoices: InvoiceSummary[] };
export const pageMimeTypes = ["image/png", "image/jpeg", "image/webp"] as const;
export type PageMime = typeof pageMimeTypes[number];
export type InvoicePage = { page_index: number; width_px: number; height_px: number; mime_type: PageMime };
export type FieldBox = { field_key?: string; page: number; x: number; y: number; width: number; height: number; confidence?: number | null };
export type SourceFieldKey = "invoice_number" | "invoice_date" | "supplier.name" | "buyer.name" | "supplier.address" | "buyer.address" | "supplier.trn" | "buyer.trn" | "subtotal_fils" | "total_vat_fils" | "grand_total_fils";
export type SourceFieldStatus = "corroborated" | "missing" | "not_observed" | "conflict" | "ambiguous" | "low_confidence";
export type SourceFieldEvidence = { field_key: SourceFieldKey; status: SourceFieldStatus; confidence_pct: number | null; explicit_aed: boolean; box: FieldBox | null };
export type SourceEvidencePass = { policy_version: "r2-source-gate-v1"; r2_ready: boolean; fields: SourceFieldEvidence[]; table_status: "corroborated" | "unsupported" | "conflict" | "low_confidence" };
export type SourceEvidence = {
  policy_version: "r2-source-gate-v1";
  first_pass: SourceEvidencePass;
  final_pass: SourceEvidencePass;
  ocr_error: "OCR_UNAVAILABLE" | "OCR_TIMEOUT" | "OCR_INVALID_OUTPUT" | null;
  admitted_model_calls: 1 | 2;
  retry_outcome: "not_needed_or_unsupported" | "budget_exhausted" | "completed" | "failed";
};
export type ReceiptTotals = { subtotal_fils: number; vat_fils: number; total_fils: number; rate_bps: number; sum_matches: boolean };
export type Finding = { id: string; rule_id: string; severity: "HIGH" | "MEDIUM"; status: "OPEN" | "ACCEPTED"; field_key: string | null; message: string; boxes: FieldBox[]; evidence?: { label: string; value: string }[]; source_ref?: string; ruleset_version?: string };
export type InvestigationToolName = "supplier_lookup" | "similar_invoices" | "rule_source_lookup" | "vat_calculator" | "unknown";
export type InvestigationToolOutcome = "found" | "not_found" | "unavailable" | "rejected" | "timeout" | "failed" | "interrupted";
export type InvestigationToolCall = { tool: InvestigationToolName; outcome: InvestigationToolOutcome; duration_ms: number | null };
export type InvestigationStatus = "VERIFIED" | "MANUAL_REVIEW" | "FAILED";
export type InvestigationAction = "REQUEST_CORRECTED_INVOICE" | "REQUEST_MISSING_RECORD" | "REVIEW_POSSIBLE_DUPLICATE" | "VERIFY_SUPPLIER_DETAILS" | "MANUAL_REVIEW" | "NO_ACTION";
export type InvoiceInvestigation = {
  finding_id: string;
  status: InvestigationStatus;
  recommendation_verified: boolean;
  action: InvestigationAction | null;
  recommendation_en: string | null;
  recommendation_ar: string | null;
  guard_version: string | null;
  tool_calls: InvestigationToolCall[];
};
export type InvoiceDetail = { id: string; batch_id?: string; invoice_number?: string | null; pages?: InvoicePage[]; status: InvoiceStatus; receipt_totals?: ReceiptTotals | null; extraction: Record<string, unknown> | null; findings: Finding[]; investigations: InvoiceInvestigation[]; source_evidence?: SourceEvidence | null; saqr: { mood: "calm" | "thinking" | "suspicious" | "alarmed"; line: string; line_verified: true; finding_id?: string | null } | null };
export type UploadReceipt = { batch_id: string; accepted: number; invoices: { id: string; status: InvoiceStatus }[] };
// Provisional server-owned follow-up presentation; agree live shape with backend owner.
export type SupplierFollowUp = { supplier_name: string; invoice_ids: string[]; severity: "HIGH" | "MEDIUM"; issues: string[] };
export type SupplierNote = { follow_up?: SupplierFollowUp; id: string; supplier_key: string; finding_ids: string[]; body: string };
export type ClientReport = { is_demo: boolean; client_id: string; id: string; batch_id: string; language: Locale; version: number; source_fingerprint: string; is_current: true; body: string; status: "DRAFT" | "OPENED" | "COPIED"; supplier_notes: SupplierNote[] };
export type ReportEventType = "OPENED" | "COPIED";
export type ReportEvent = { report_id: string; event_id: string; event_type: ReportEventType; status: ReportEventType; recorded_at: string; replayed: boolean };
export interface SaqrApi {
  listClients(signal?: AbortSignal): Promise<Client[]>;
  createClient(input: ClientInput, signal?: AbortSignal): Promise<Client>;
  createBatch(clientId: string, signal?: AbortSignal): Promise<{ id: string }>;
  loadDemo(batchId: string, signal?: AbortSignal): Promise<void>;
  upload(batchId: string, files: readonly File[], signal?: AbortSignal): Promise<UploadReceipt>;
  getBatch(batchId: string, signal?: AbortSignal): Promise<Batch>;
  retryInvoice(invoiceId: string, signal?: AbortSignal): Promise<void>;
  getInvoicePage(invoiceId: string, pageIndex: number, signal?: AbortSignal): Promise<Blob>;
  getInvoice(invoiceId: string, signal?: AbortSignal): Promise<InvoiceDetail>;
  getReport(batchId: string, locale: Locale, signal?: AbortSignal): Promise<ClientReport>;
  generateReport(batchId: string, locale: Locale, signal?: AbortSignal): Promise<ClientReport>;
  recordReportEvent(reportId: string, type: ReportEventType, key: string, signal?: AbortSignal): Promise<ReportEvent>;
}
