import type { InvoiceDetail, InvoiceSummary, Finding, InvoicePage } from "./contracts";

// Synthetic scenario fixtures only; not a tax evaluation set.
export const demoCases = [
  { number: "DEMO-001", risk: "CLEAR", vat: 25000 },
  { number: "DEMO-002", risk: "HIGH", vat: 50000 },
  { number: "DEMO-003", risk: "MEDIUM", vat: 75000 },
  { number: "DEMO-004", risk: "CLEAR", vat: 10000 },
  { number: "DEMO-005", risk: "CLEAR", vat: 20000 },
  { number: "DEMO-006", risk: null, vat: null },
  { number: "DEMO-007", risk: null, vat: null },
  { number: "DEMO-008", risk: "CLEAR", vat: 35000 },
] as const;

export function demoSupplierName(index: number): string {
  return index === 1 ? "Example Al Noor Supplies" : index === 2 ? "Example Gulf Office Trading" : "Sample supplier";
}

export function makeDemoInvoice(id: string, index: number): { summary: InvoiceSummary; detail: InvoiceDetail } {
  const scenario = demoCases[index];
  if (!scenario) throw new RangeError("Unknown demo scenario");
  const status = index === 5 ? "NEEDS_MANUAL_REVIEW" : index === 6 ? "FAILED" : "READY";
  const findings: Finding[] = scenario.risk === "HIGH" || scenario.risk === "MEDIUM" ? [{
    id: id + "-finding", rule_id: scenario.risk === "HIGH" ? "R1_REQUIRED_DETAILS" : "R2_VAT_ARITHMETIC",
    severity: scenario.risk, status: "OPEN", field_key: scenario.risk === "HIGH" ? "supplier.trn" : "total_vat_fils",
    message: scenario.risk === "HIGH" ? "Supplier tax registration number is missing." : "Recorded VAT differs from the calculated amount.",
    boxes: scenario.risk === "HIGH" ? [] : [{ page: 1, x: .65, y: .38, width: .27, height: .055, field_key: "total_vat_fils" }],
    evidence: scenario.risk === "HIGH" ? [{ label: "Supplier TRN", value: "Not present" }] : [{ label: "Recorded VAT", value: "AED 750.00" }, { label: "Expected VAT", value: "AED 800.00" }],
    ruleset_version: "demo-v1",
  }] : [];
  const summary: InvoiceSummary = { id, invoice_number: scenario.number, status, risk_level: scenario.risk === "CLEAR" ? null : scenario.risk, input_vat_fils: scenario.vat, ...(status === "FAILED" ? { retryable: true } : {}) };
  return { summary, detail: { id, status, invoice_number: scenario.number, pages: demoPages(index), extraction: null, findings, investigations: [], saqr: status !== "READY" ? null : { mood: scenario.risk === "HIGH" ? "alarmed" : scenario.risk === "MEDIUM" ? "suspicious" : "calm", line: findings[0]?.message ?? "Synthetic example: no review flags.", line_verified: true, finding_id: findings[0]?.id ?? null } } };
}


export function demoPages(index: number): InvoicePage[] {
  return Array.from({ length: index === 2 ? 2 : 1 }, (_, page_index) => ({
    page_index, width_px: 800, height_px: 1000, mime_type: "image/png",
  }));
}

/** Original synthetic invoice raster, with fixed coordinates for the demo VAT evidence. */
export async function demoPageBlob(index: number, pageIndex: number): Promise<Blob> {
  const scenario = demoCases[index];
  if (!scenario || !demoPages(index)[pageIndex]) throw new Error("Unknown demo page");
  const canvas = document.createElement("canvas");
  canvas.width = 800; canvas.height = 1000;
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("Preview unavailable");
  ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, 800, 1000);
  ctx.fillStyle = "#123B3A"; ctx.fillRect(48, 45, 704, 90);
  ctx.fillStyle = "#fff"; ctx.font = "bold 36px sans-serif"; ctx.fillText("TAX INVOICE", 70, 102);
  ctx.fillStyle = "#123B3A"; ctx.font = "24px sans-serif";
  ctx.fillText(scenario.number, 56, 185);
  ctx.fillText(demoSupplierName(index), 56, 230);
  ctx.font = "20px sans-serif";
  ctx.fillText("Illustrative document · Page " + (pageIndex + 1), 56, 272);
  ctx.strokeStyle = "#bcc8c5"; ctx.beginPath(); ctx.moveTo(56, 305); ctx.lineTo(744, 305); ctx.stroke();
  ctx.font = "25px sans-serif";
  if (index === 2 && pageIndex === 1) {
    ctx.fillText("Taxable amount", 56, 355); ctx.fillText("16,000.00", 530, 355);
    ctx.fillText("VAT (AED)", 56, 416);
    ctx.font = "bold 32px sans-serif"; ctx.fillText("750.00", 534, 416);
    ctx.font = "25px sans-serif"; ctx.fillText("Grand total", 56, 485); ctx.fillText("16,750.00", 530, 485);
  } else {
    ctx.fillText("Description", 56, 355); ctx.fillText("Services", 56, 405);
    if (index !== 1 && index !== 5 && index !== 6) ctx.fillText("Supplier TRN: 100000000000003", 56, 475);
    if (scenario.vat !== null && index !== 2) ctx.fillText("VAT (AED) " + (scenario.vat / 100).toFixed(2), 56, 540);
    if (index === 2) ctx.fillText("Totals on page 2", 56, 540);
  }
  ctx.fillStyle = "#64716c"; ctx.font = "20px sans-serif";
  ctx.fillText("SYNTHETIC SAMPLE — NOT FOR PAYMENT", 56, 930);
  try {
    return await new Promise<Blob>((resolve, reject) => canvas.toBlob(blob => blob ? resolve(blob) : reject(new Error("Preview unavailable")), "image/png"));
  } finally { canvas.width = 0; canvas.height = 0; }
}
