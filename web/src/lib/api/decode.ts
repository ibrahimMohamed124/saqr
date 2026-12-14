import { pageMimeTypes, batchStatuses, invoiceStatuses, MAX_BATCH_INVOICES, type Batch, type Client, type ClientReport, type FieldBox, type Finding, type InvoiceDetail, type InvoiceInvestigation, type ReceiptTotals, type SourceEvidence, type SourceEvidencePass, type SourceFieldEvidence, type InvoicePage, type InvoiceStatus, type InvoiceSummary, type UploadReceipt, type ReportEvent } from "./contracts";

export class ContractError extends Error {
  constructor(field: string) { super("Invalid API response: " + field); this.name = "ContractError"; }
}
function object(v: unknown): Record<string, unknown> {
  if (!v || typeof v !== "object" || Array.isArray(v)) throw new ContractError("object");
  return v as Record<string, unknown>;
}
function string(v: unknown): string { if (typeof v !== "string") throw new ContractError("string"); return v; }
function nonblank(v: unknown): string {
  const value = string(v);
  if (!value.trim()) throw new ContractError("blank report field");
  return value;
}
function nullable(v: unknown): string | null { return v === null ? null : string(v); }
function optional(v: unknown): string | null | undefined { return v === undefined ? undefined : nullable(v); }
function integer(v: unknown): number { if (typeof v !== "number" || !Number.isSafeInteger(v) || v < 0) throw new ContractError("nonnegative integer"); return v; }
function oneOf<const T extends readonly string[]>(v: unknown, values: T): T[number] {
  if (typeof v !== "string" || !values.some(item => item === v)) throw new ContractError("enum");
  return v as T[number];
}
function array<T>(v: unknown, decode: (item: unknown) => T): T[] { if (!Array.isArray(v)) throw new ContractError("array"); return v.map(decode); }
const status = (v: unknown): InvoiceStatus => oneOf(v, invoiceStatuses);
export function decodeId(v: unknown) { return { id: string(object(v).id) }; }
export function decodeClient(v: unknown): Client {
  const o = object(v), id = string(o.id), display_name = string(o.display_name);
  if (!id.trim() || !display_name.trim()) throw new ContractError("client identity");
  return { id, display_name, contact_name: optional(o.contact_name), contact_whatsapp: optional(o.contact_whatsapp), contact_email: optional(o.contact_email) };
}
export function decodeClientList(v: unknown): Client[] {
  const clients = array(v, decodeClient);
  if (new Set(clients.map(client => client.id)).size !== clients.length) throw new ContractError("duplicate client IDs");
  return clients;
}
export function decodeBatch(v: unknown): Batch {
  const o = object(v), p = object(o.progress);
  const id = string(o.id);
  const batchStatus = oneOf(o.status, batchStatuses);
  const invoices = array(o.invoices, (value): InvoiceSummary => {
    const i = object(value);
    const invoiceStatus = status(i.status);
    const invoiceId = string(i.id);
    const risk = i.risk_level === null ? null : oneOf(i.risk_level, ["HIGH", "MEDIUM", "CLEAR"]);
    if (!invoiceId.trim() || (invoiceStatus !== "READY" && risk !== null)) throw new ContractError("invoice summary");
    const retryable = i.retryable;
    if (retryable !== undefined && (typeof retryable !== "boolean" || (retryable && invoiceStatus !== "FAILED"))) throw new ContractError("retryable");
    return {
      id: invoiceId, invoice_number: nullable(i.invoice_number), status: invoiceStatus,
      risk_level: risk, input_vat_fils: i.input_vat_fils === null ? null : integer(i.input_vat_fils),
      ...(typeof retryable === "boolean" ? { retryable } : {}),
    };
  });
  const progress = { total: integer(p.total), ready: integer(p.ready), manual_review: integer(p.manual_review), failed: integer(p.failed) };
  const ready = invoices.filter(i => i.status === "READY").length;
  const manual = invoices.filter(i => i.status === "NEEDS_MANUAL_REVIEW").length;
  const failed = invoices.filter(i => i.status === "FAILED").length;
  const total = invoices.length;
  const expectedStatus = total === 0 ? "CREATED" : ready + manual + failed < total ? "PROCESSING"
    : failed === total ? "FAILED" : ready === total ? "COMPLETED" : "COMPLETED_WITH_REVIEW";
  if (!id.trim() || total > MAX_BATCH_INVOICES || new Set(invoices.map(i => i.id)).size !== total
    || progress.total !== total || progress.ready !== ready || progress.manual_review !== manual || progress.failed !== failed
    || batchStatus !== expectedStatus) throw new ContractError("batch progress");
  const unknown = o.vat_at_risk_unquantified_invoice_count === undefined ? undefined : integer(o.vat_at_risk_unquantified_invoice_count);
  const flaggedUnknown = invoices.filter(i => i.status === "READY" && (i.risk_level === "HIGH" || i.risk_level === "MEDIUM") && i.input_vat_fils === null).length;
  if (unknown !== undefined && unknown !== flaggedUnknown) throw new ContractError("unquantified invoice count");
  return {
    id, ...(o.client_id === undefined ? {} : { client_id: nonblank(o.client_id) }), status: batchStatus, currency: oneOf(o.currency, ["AED"]), progress,
    vat_at_risk_fils: integer(o.vat_at_risk_fils), invoices,
    ...(unknown === undefined ? {} : { vat_at_risk_unquantified_invoice_count: unknown }),
  };
}
function box(v: unknown): FieldBox | null {
  try {
    const o = object(v);
    const coords = [o.x, o.y, o.width, o.height];
    if (!coords.every(n => typeof n === "number" && Number.isFinite(n) && n >= 0 && n <= 1)) return null;
    const [x, y, width, height] = coords as number[];
    if (width <= 0 || height <= 0 || x + width > 1 || y + height > 1) return null;
    const field = o.field_key === undefined ? undefined : string(o.field_key);
    const confidence = o.confidence === undefined ? undefined
      : o.confidence === null ? null
      : typeof o.confidence === "number" && Number.isFinite(o.confidence)
          && o.confidence >= 0 && o.confidence <= 1
        ? o.confidence : null;
    if (o.confidence !== undefined && o.confidence !== null && confidence === null) return null;
    return {
      page: integer(o.page), x, y, width, height,
      ...(field === undefined ? {} : { field_key: field }),
      ...(confidence === undefined ? {} : { confidence }),
    };
  } catch (error) { if (error instanceof ContractError) return null; throw error; }
}
function finding(v: unknown, pages?: InvoicePage[]): Finding {
  const o = object(v), field_key = nullable(o.field_key);
  const id = string(o.id);
  if (!id.trim()) throw new ContractError("finding identity");
  const boxes = array(o.boxes, box).filter((b): b is FieldBox => b !== null)
    .filter(b => (pages === undefined || b.page < pages.length) && (b.field_key === undefined || b.field_key === field_key));
  const evidence = o.evidence === undefined ? undefined : array(o.evidence, item => {
    const e = object(item);
    return { label: string(e.label), value: string(e.value) };
  });
  return {
    id, rule_id: string(o.rule_id), severity: oneOf(o.severity, ["HIGH", "MEDIUM"]),
    status: oneOf(o.status, ["OPEN", "ACCEPTED"]), field_key, message: string(o.message), boxes,
    ...(evidence === undefined ? {} : { evidence }),
    ...(typeof o.source_ref === "string" ? { source_ref: o.source_ref } : {}),
    ...(typeof o.ruleset_version === "string" ? { ruleset_version: o.ruleset_version } : {}),
  };
}
function investigation(v: unknown): InvoiceInvestigation {
  const o = object(v);
  const finding_id = nonblank(o.finding_id);
  const status = oneOf(o.status, ["VERIFIED", "MANUAL_REVIEW", "FAILED"]);
  if (typeof o.recommendation_verified !== "boolean") throw new ContractError("investigation verification");
  const action = o.action === null ? null : oneOf(o.action, [
    "REQUEST_CORRECTED_INVOICE", "REQUEST_MISSING_RECORD", "REVIEW_POSSIBLE_DUPLICATE",
    "VERIFY_SUPPLIER_DETAILS", "MANUAL_REVIEW", "NO_ACTION",
  ]);
  const recommendation_en = o.recommendation_en === null ? null : nonblank(o.recommendation_en);
  const recommendation_ar = o.recommendation_ar === null ? null : nonblank(o.recommendation_ar);
  const guard_version = o.guard_version === null ? null : nonblank(o.guard_version);
  if (o.recommendation_verified) {
    if (status !== "VERIFIED" || action === null || recommendation_en === null
        || recommendation_ar === null || guard_version === null) {
      throw new ContractError("verified investigation completeness");
    }
  } else if (status === "VERIFIED" || action !== null || recommendation_en !== null
      || recommendation_ar !== null || guard_version !== null) {
    throw new ContractError("unverified investigation content");
  }
  const tool_calls = array(o.tool_calls, item => {
    const tool = object(item);
    return {
      tool: oneOf(tool.tool, [
        "supplier_lookup", "similar_invoices", "rule_source_lookup", "vat_calculator", "unknown",
      ]),
      outcome: oneOf(tool.outcome, [
        "found", "not_found", "unavailable", "rejected", "timeout", "failed", "interrupted",
      ]),
      duration_ms: tool.duration_ms === null ? null : integer(tool.duration_ms),
    };
  });
  if (tool_calls.length > 5) throw new ContractError("investigation tool-call limit");
  return {
    finding_id, status, recommendation_verified: o.recommendation_verified,
    action, recommendation_en, recommendation_ar, guard_version, tool_calls,
  };
}

function sourceField(v: unknown): SourceFieldEvidence {
  const o = object(v);
  const field_key = oneOf(o.field_key, [
    "invoice_number", "invoice_date", "supplier.name", "buyer.name",
    "supplier.address", "buyer.address", "supplier.trn", "buyer.trn",
    "subtotal_fils", "total_vat_fils", "grand_total_fils",
  ]);
  const status = oneOf(o.status, [
    "corroborated", "missing", "not_observed", "conflict", "ambiguous", "low_confidence",
  ]);
  const confidence_pct = o.confidence_pct === null ? null
    : typeof o.confidence_pct === "number" && Number.isFinite(o.confidence_pct)
        && o.confidence_pct >= 0 && o.confidence_pct <= 100
      ? o.confidence_pct : (() => { throw new ContractError("source confidence"); })();
  if (typeof o.explicit_aed !== "boolean") throw new ContractError("source currency evidence");
  const boxValue = o.box === null ? null : box(o.box);
  if (o.box !== null && boxValue === null) throw new ContractError("source geometry");
  if (boxValue && boxValue.field_key !== field_key) throw new ContractError("source geometry field");
  if (status === "corroborated") {
    if (!boxValue || confidence_pct === null || typeof boxValue.confidence !== "number"
        || Math.abs(boxValue.confidence * 100 - confidence_pct) > 0.01) {
      throw new ContractError("corroborated source evidence");
    }
  } else if (boxValue !== null) {
    throw new ContractError("unverified source geometry");
  }
  if (o.explicit_aed && !["subtotal_fils", "total_vat_fils", "grand_total_fils"].includes(field_key)) {
    throw new ContractError("source currency field");
  }
  return { field_key, status, confidence_pct, explicit_aed: o.explicit_aed, box: boxValue };
}

function sourcePass(v: unknown): SourceEvidencePass {
  const o = object(v);
  const policy_version = oneOf(o.policy_version, ["r2-source-gate-v1"]);
  if (typeof o.r2_ready !== "boolean") throw new ContractError("source readiness");
  const fields = array(o.fields, sourceField);
  if (fields.length > 20 || new Set(fields.map(item => item.field_key)).size !== fields.length) {
    throw new ContractError("source field uniqueness");
  }
  return {
    policy_version,
    r2_ready: o.r2_ready,
    fields,
    table_status: oneOf(o.table_status, ["corroborated", "unsupported", "conflict", "low_confidence"]),
  };
}

function sourceEvidence(v: unknown): SourceEvidence | null {
  if (v == null) return null;
  const o = object(v);
  const policy_version = oneOf(o.policy_version, ["r2-source-gate-v1"]);
  const first_pass = sourcePass(o.first_pass);
  const final_pass = sourcePass(o.final_pass);
  if (first_pass.policy_version !== policy_version || final_pass.policy_version !== policy_version) {
    throw new ContractError("source policy version mismatch");
  }
  const ocr_error = o.ocr_error === null ? null : oneOf(o.ocr_error, [
    "OCR_UNAVAILABLE", "OCR_TIMEOUT", "OCR_INVALID_OUTPUT",
  ]);
  const admitted_model_calls = integer(o.admitted_model_calls);
  if (admitted_model_calls !== 1 && admitted_model_calls !== 2) {
    throw new ContractError("source model call count");
  }
  return {
    policy_version,
    first_pass,
    final_pass,
    ocr_error,
    admitted_model_calls,
    retry_outcome: oneOf(o.retry_outcome, [
      "not_needed_or_unsupported", "budget_exhausted", "completed", "failed",
    ]),
  };
}

function receiptTotals(v: unknown): ReceiptTotals | null {
  if (v == null) return null;
  const o = object(v);
  const subtotal_fils = integer(o.subtotal_fils);
  const vat_fils = integer(o.vat_fils);
  const total_fils = integer(o.total_fils);
  const rate_bps = integer(o.rate_bps);
  if (rate_bps > 10_000 || typeof o.sum_matches !== "boolean"
      || o.sum_matches !== (subtotal_fils + vat_fils === total_fils)) {
    throw new ContractError("receipt totals consistency");
  }
  return { subtotal_fils, vat_fils, total_fils, rate_bps, sum_matches: o.sum_matches };
}

export function decodeInvoice(v: unknown): InvoiceDetail {
  const o = object(v), id = string(o.id);
  const batchId = o.batch_id === undefined ? undefined : string(o.batch_id);
  if (!id.trim() || (batchId !== undefined && !batchId.trim())) throw new ContractError("invoice identity");
  const pages = o.pages === undefined ? undefined : array(o.pages, (item): InvoicePage => {
    const p = object(item);
    const width_px = integer(p.width_px), height_px = integer(p.height_px);
    if (!width_px || !height_px || width_px * height_px > 50_000_000) throw new ContractError("page dimensions");
    return { page_index: integer(p.page_index), width_px, height_px, mime_type: oneOf(p.mime_type, pageMimeTypes) };
  });
  if (pages && (pages.length > 30 || pages.some((p, i) => p.page_index !== i))) throw new ContractError("page sequence");
  const findings = array(o.findings, item => finding(item, pages));
  if (new Set(findings.map(f => f.id)).size !== findings.length) throw new ContractError("duplicate findings");
  const investigations = o.investigations === undefined ? [] : array(o.investigations, investigation);
  if (investigations.some(item => !findings.some(f => f.id === item.finding_id))
      || new Set(investigations.map(item => item.finding_id)).size !== investigations.length) {
    throw new ContractError("investigation finding scope");
  }
  const s = o.saqr == null ? null : object(o.saqr);
  return {
    id, status: status(o.status), extraction: o.extraction === null ? null : object(o.extraction), findings, investigations,
    receipt_totals: receiptTotals(o.receipt_totals),
    source_evidence: sourceEvidence(o.source_evidence),
    ...(batchId === undefined ? {} : { batch_id: batchId }),
    ...(o.invoice_number === undefined ? {} : { invoice_number: nullable(o.invoice_number) }),
    ...(pages === undefined ? {} : { pages }),
    saqr: s?.line_verified === true ? { mood: oneOf(s.mood, ["calm", "thinking", "suspicious", "alarmed"]), line: string(s.line), line_verified: true, ...(s.finding_id === undefined ? {} : { finding_id: nullable(s.finding_id) }) } : null,
  };
}
export function decodeUpload(v: unknown): UploadReceipt {
  const o = object(v);
  return { batch_id: string(o.batch_id), accepted: integer(o.accepted), invoices: array(o.invoices, item => { const i = object(item); return { id: string(i.id), status: status(i.status) }; }) };
}
export function decodeReport(v: unknown): ClientReport {
  const o = object(v);
  if (typeof o.is_demo !== "boolean") throw new ContractError("report provenance");
  const version = integer(o.version);
  if (version < 1 || o.is_current !== true) throw new ContractError("report version");
  const source_fingerprint = string(o.source_fingerprint);
  if (!/^[0-9a-f]{64}$/.test(source_fingerprint)) throw new ContractError("report fingerprint");
  return {
    id: nonblank(o.id), batch_id: nonblank(o.batch_id),
    is_demo: o.is_demo,
    client_id: nonblank(o.client_id),
    language: oneOf(o.language, ["en", "ar"]), body: nonblank(o.body),
    version, source_fingerprint, is_current: true,
    status: oneOf(o.status, ["DRAFT", "OPENED", "COPIED"]),
    supplier_notes: array(o.supplier_notes, v => {
      const n = object(v);
      const f = n.follow_up === undefined ? undefined : object(n.follow_up);
      return {
        id: nonblank(n.id), supplier_key: nonblank(n.supplier_key),
        finding_ids: array(n.finding_ids, nonblank), body: nonblank(n.body),
        ...(f === undefined ? {} : { follow_up: {
          supplier_name: nonblank(f.supplier_name), invoice_ids: array(f.invoice_ids, nonblank),
          severity: oneOf(f.severity, ["HIGH", "MEDIUM"]), issues: array(f.issues, nonblank),
        } }),
      };
    }),
  };
}

export function decodeReportEvent(v: unknown): ReportEvent {
  const o = object(v);
  const event_type = oneOf(o.event_type, ["OPENED", "COPIED"]);
  const status = oneOf(o.status, ["OPENED", "COPIED"]);
  const recorded_at = nonblank(o.recorded_at);
  if (typeof o.replayed !== "boolean" || !Number.isFinite(Date.parse(recorded_at))
      || (event_type === "COPIED" && status !== "COPIED")) throw new ContractError("report event");
  return { report_id: nonblank(o.report_id), event_id: nonblank(o.event_id), event_type, status, recorded_at, replayed: o.replayed };
}
