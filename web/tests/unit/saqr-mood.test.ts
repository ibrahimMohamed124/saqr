import { describe, expect, it } from "vitest";
import { batchMood, invoiceMood, verifiedSaqrLine } from "@/lib/saqr-mood";
import type { Batch, Finding, InvoiceDetail, InvoiceSummary } from "@/lib/api/contracts";

const summary = (status: InvoiceSummary["status"], risk_level: InvoiceSummary["risk_level"] = null): InvoiceSummary => ({
  id: status + String(risk_level), invoice_number: null, status, risk_level, input_vat_fils: null,
});
function batch(...invoices: InvoiceSummary[]): Batch {
  const ready = invoices.filter(i => i.status === "READY").length;
  const manual_review = invoices.filter(i => i.status === "NEEDS_MANUAL_REVIEW").length;
  const failed = invoices.filter(i => i.status === "FAILED").length;
  return {
    id: "batch", currency: "AED",
    status: !invoices.length ? "CREATED" : ready + manual_review + failed < invoices.length ? "PROCESSING"
      : failed === invoices.length ? "FAILED" : ready === invoices.length ? "COMPLETED" : "COMPLETED_WITH_REVIEW",
    progress: { total: invoices.length, ready, manual_review, failed },
    vat_at_risk_fils: 0, invoices,
  };
}
const finding = (severity: Finding["severity"], status: Finding["status"] = "OPEN"): Finding => ({
  id: severity, rule_id: "R2_VAT_ARITHMETIC", severity, status, field_key: null, boxes: [], message: "Review",
});
const invoice = (status: InvoiceDetail["status"], ...findings: Finding[]): InvoiceDetail => ({
  id: "invoice", status, findings, investigations: [], extraction: null, saqr: { mood: "calm", line: "Checked line", line_verified: true },
});

describe("authoritative character presentation", () => {
  it("prioritizes high and medium findings over processing", () => {
    expect(batchMood(batch(summary("READY", "HIGH"), summary("EXTRACTING")))).toBe("alarmed");
    expect(batchMood(batch(summary("READY", "MEDIUM"), summary("CHECKING_RULES")))).toBe("suspicious");
    expect(batchMood(batch(summary("EXTRACTING")))).toBe("thinking");
  });
  it("celebrates only genuinely all-clear nonempty terminal batches", () => {
    expect(batchMood(batch(summary("READY"), summary("READY", "CLEAR")))).toBe("celebrate");
    expect(batchMood(batch())).toBe("calm");
    expect(batchMood(batch(summary("READY"), summary("NEEDS_MANUAL_REVIEW")))).toBe("calm");
    expect(batchMood(batch(summary("FAILED")))).toBe("calm");
    expect(batchMood(batch(summary("READY", "HIGH")))).toBe("alarmed");
  });
  it("derives invoice mood from open findings, not the server line mood", () => {
    expect(invoiceMood(invoice("READY", finding("HIGH"), finding("MEDIUM")))).toBe("alarmed");
    expect(invoiceMood(invoice("READY", finding("HIGH", "ACCEPTED"), finding("MEDIUM")))).toBe("suspicious");
    expect(invoiceMood(invoice("READY", finding("HIGH", "ACCEPTED")))).toBe("calm");
    expect(invoiceMood(invoice("INVESTIGATING", finding("HIGH")))).toBe("thinking");
    expect(invoiceMood(invoice("NEEDS_MANUAL_REVIEW", finding("HIGH")))).toBe("calm");
  });
  it("only exposes nonblank verified lines on READY invoices", () => {
    expect(verifiedSaqrLine(invoice("READY"))).toBe("Checked line");
    expect(verifiedSaqrLine(invoice("FAILED"))).toBeNull();
    expect(verifiedSaqrLine(invoice("NEEDS_MANUAL_REVIEW"))).toBeNull();
    const invalid = invoice("READY");
    if (invalid.saqr) invalid.saqr.line = "   ";
    expect(verifiedSaqrLine(invalid)).toBeNull();
    expect(verifiedSaqrLine({ ...invalid, saqr: null })).toBeNull();
  });
});
