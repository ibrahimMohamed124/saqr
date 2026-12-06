import { describe, expect, it } from "vitest";
import { batchNarration, invoiceNarration } from "@/lib/saqr-narration";
import type { Batch, InvoiceSummary } from "@/lib/api/contracts";
import { makeDemoInvoice } from "@/lib/api/fixtures";

function batch(...statuses: [InvoiceSummary["status"], InvoiceSummary["risk_level"]?][]): Batch {
  const invoices = statuses.map(([status, risk_level], i) => ({ id: String(i), invoice_number: null, status, risk_level: risk_level ?? null, input_vat_fils: null }));
  const ready = invoices.filter(i => i.status === "READY").length;
  const manual_review = invoices.filter(i => i.status === "NEEDS_MANUAL_REVIEW").length;
  const failed = invoices.filter(i => i.status === "FAILED").length;
  const total = invoices.length;
  return { id: "batch", currency: "AED", status: !total ? "CREATED" : ready+manual_review+failed<total ? "PROCESSING" : failed===total ? "FAILED" : ready===total ? "COMPLETED" : "COMPLETED_WITH_REVIEW",
    progress:{total,ready,manual_review,failed},vat_at_risk_fils:0,invoices };
}

describe("state-driven narration", () => {
  it("narrates terminal review and failures without claiming clearance", () => {
    expect(batchNarration(batch())).toBeNull();
    expect(batchNarration(batch(["READY"],["EXTRACTING"]))).toBeNull();
    expect(batchNarration(batch(...Array.from({length:5}, () => ["NEEDS_MANUAL_REVIEW"] as ["NEEDS_MANUAL_REVIEW"])))).toBe("All 5 invoices need manual review before I can confirm the VAT results.");
    expect(batchNarration(batch(["FAILED"]))).toContain("couldn't process 1 invoice");
    expect(batchNarration(batch(["NEEDS_MANUAL_REVIEW"]))).toContain("This invoice needs manual review");
    expect(batchNarration(batch(["READY"]))).toContain("No findings were flagged");
    expect(batchNarration(batch(["READY","HIGH"],["READY","MEDIUM"],["NEEDS_MANUAL_REVIEW"],["FAILED"],["READY"]))).toBe("Processing has ended for 5 invoices. 2 invoices need attention for flagged findings. 1 invoice needs manual review. 1 invoice could not be processed.");
  });
  it("uses checked server lines first and falls back to the exact rule finding with confirmed geometry", () => {
    const { detail } = makeDemoInvoice("vat", 2);
    const expected = {id:detail.findings[0].id,page:1};
    expect(invoiceNarration(detail)).toEqual({line:detail.saqr!.line,focus:expected});
    expect(invoiceNarration({...detail,saqr:null})).toEqual({line:detail.findings[0].message.trim(),focus:expected});
    expect(invoiceNarration({...detail,saqr:null,findings:[{...detail.findings[0],boxes:[]}]})).toEqual({line:detail.findings[0].message.trim(),focus:null});
    expect(invoiceNarration({...detail,saqr:{...detail.saqr!,finding_id:"stale"}})?.focus).toBeNull();
  });
  it("does not promote a review, failed or accepted finding to a confirmed overlay", () => {
    const { detail } = makeDemoInvoice("vat", 2);
    expect(invoiceNarration({...detail,status:"NEEDS_MANUAL_REVIEW"})).toEqual({line:"I couldn't verify all the evidence. Please review the original invoice before taking action.",focus:null});
    expect(invoiceNarration({...detail,status:"FAILED"})?.focus).toBeNull();
    expect(invoiceNarration({...detail,status:"EXTRACTING"})).toBeNull();
    expect(invoiceNarration({...detail,saqr:null,findings:[{...detail.findings[0],status:"ACCEPTED"}]})).toEqual({line:"The configured checks are complete. There are no open findings for this invoice.",focus:null});
  });
});
