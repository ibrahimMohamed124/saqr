import { describe, expect, it } from "vitest";
import { ContractError, decodeBatch, decodeClient, decodeInvoice, decodeReport, decodeUpload } from "@/lib/api/decode";

const batch = () => ({ id: "batch", status: "PROCESSING", currency: "AED", progress: { total: 1, ready: 0, manual_review: 0, failed: 0 }, vat_at_risk_fils: 0, invoices: [{ id: "invoice", invoice_number: null, status: "UPLOADED", risk_level: null, input_vat_fils: null }] });
const geometry = { page: 0, x: 0.1, y: 0.2, width: 0.3, height: 0.1 };
const detail = () => ({ id: "invoice", status: "READY", extraction: null, findings: [{ id: "finding", rule_id: "R1_REQUIRED_DETAILS", severity: "HIGH", status: "OPEN", field_key: "supplier.trn", message: "Review", boxes: [geometry] }], saqr: { mood: "alarmed", line: "Verified example", line_verified: true } });

describe("runtime wire validation", () => {
  it("decodes documented batch shape without calculating risk", () => {
    const input = { ...batch(), vat_at_risk_fils: 12345 };
    expect(decodeBatch(input)).toEqual(input);
  });
  it.each([-1, 0.5, NaN, Infinity, Number.MAX_SAFE_INTEGER + 1, "120", null])("rejects malformed money %s", value => {
    expect(() => decodeBatch({ ...batch(), vat_at_risk_fils: value })).toThrow(ContractError);
  });
  it("rejects unsupported status and currency", () => {
    expect(() => decodeBatch({ ...batch(), currency: "USD" })).toThrow(ContractError);
    expect(() => decodeBatch({ ...batch(), invoices: [{ ...batch().invoices[0], status: "UNKNOWN" }] })).toThrow(ContractError);
  });
  it("keeps nullable fields and rejects a malformed client", () => {
    expect(decodeClient({ id: "client", display_name: "Example", contact_email: null }).contact_email).toBeNull();
    expect(() => decodeClient({ id: 4, display_name: "Example" })).toThrow(ContractError);
  });
  it("preserves verified line and valid geometry", () => {
    const result = decodeInvoice(detail());
    expect(result.saqr?.line).toBe("Verified example");
    expect(result.findings[0].boxes).toEqual([geometry]);
  });
  it("decodes a consistent receipt summary and rejects inconsistent totals", () => {
    const summary = { subtotal_fils: 12667, vat_fils: 633, total_fils: 13300, rate_bps: 500, sum_matches: true };
    expect(decodeInvoice({ ...detail(), status: "NEEDS_MANUAL_REVIEW", receipt_totals: summary }).receipt_totals).toEqual(summary);
    expect(() => decodeInvoice({ ...detail(), receipt_totals: { ...summary, total_fils: 13301 } })).toThrow(ContractError);
    expect(() => decodeInvoice({ ...detail(), receipt_totals: { ...summary, rate_bps: 10001 } })).toThrow(ContractError);
  });
  it.each([false, undefined, "true", 1])("discards unverified line flag %s", flag => {
    expect(decodeInvoice({ ...detail(), saqr: { ...detail().saqr, line_verified: flag } }).saqr).toBeNull();
  });
  it("discards invalid boxes while retaining finding", () => {
    const input = detail();
    input.findings[0].boxes = [geometry, { ...geometry, x: -0.1 }, { ...geometry, width: 0 }, { ...geometry, x: 0.9 }, { ...geometry, page: -1 }, { ...geometry, y: NaN }];
    const result = decodeInvoice(input);
    expect(result.findings).toHaveLength(1);
    expect(result.findings[0].boxes).toEqual([geometry]);
  });
  it("rejects invalid upload receipts", () => {
    expect(() => decodeUpload({ batch_id: "batch", accepted: -1, invoices: [] })).toThrow(ContractError);
  });
  it("validates report language and supplier notes", () => {
    const report = { id: "report", batch_id: "batch", client_id: "client", is_demo: true, language: "ar", version: 1, source_fingerprint: "a".repeat(64), is_current: true, body: "Synthetic", status: "DRAFT", supplier_notes: [] };
    expect(decodeReport(report)).toEqual(report);
    expect(() => decodeReport({ ...report, language: "fr" })).toThrow(ContractError);
    expect(() => decodeReport({ ...report, supplier_notes: null })).toThrow(ContractError);
    for (const source_fingerprint of [undefined, "short", "g".repeat(64)]) {
      expect(() => decodeReport({ ...report, source_fingerprint })).toThrow(ContractError);
    }
    for (const version of [0, -1, 1.5, "2"]) expect(() => decodeReport({ ...report, version })).toThrow(ContractError);
    expect(() => decodeReport({ ...report, is_current: false })).toThrow(ContractError);
    expect(() => decodeReport({ ...report, is_demo: undefined })).toThrow(ContractError);
    expect(() => decodeReport({ ...report, client_id: undefined })).toThrow(ContractError);
  });
});
