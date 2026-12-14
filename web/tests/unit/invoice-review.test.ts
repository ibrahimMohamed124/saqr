import { describe, expect, it, vi } from "vitest";
import { decodeInvoice, ContractError } from "@/lib/api/decode";
import { createHttpApi } from "@/lib/api/http";
import {
  groupFindingsForDisplay,
  overlaysForPage,
  findingPage,
  pageDimensionsMatch,
} from "@/lib/invoice-review";
import type { Finding } from "@/lib/api/contracts";

const page = (page_index: number) => ({ page_index, width_px: 800, height_px: 1000, mime_type: "image/png" });
const box = { page: 1, x: .65, y: .38, width: .27, height: .055, field_key: "total_vat_fils" };
const detail = () => ({
  id: "invoice", batch_id: "batch", invoice_number: "DEMO-003", status: "READY",
  pages: [page(0), page(1)], extraction: null, saqr: null,
  findings: [
    { id: "vat", rule_id: "R2_VAT_ARITHMETIC", severity: "MEDIUM", status: "OPEN",
      field_key: "total_vat_fils", message: "Review VAT", boxes: [box],
      evidence: [{ label: "Recorded VAT", value: "AED 750.00" }] },
    { id: "missing", rule_id: "R1_REQUIRED_DETAILS", severity: "HIGH", status: "OPEN",
      field_key: "supplier.trn", message: "Missing TRN", boxes: [] },
    { id: "accepted", rule_id: "R2_VAT_ARITHMETIC", severity: "HIGH", status: "ACCEPTED",
      field_key: "total_vat_fils", message: "Reviewed", boxes: [box] },
  ],
});

const displayFinding = (id: string, rule_id: string, field_key: string | null): Finding => ({
  id,
  rule_id,
  severity: "HIGH",
  status: "OPEN",
  field_key,
  message: `Finding ${id}`,
  boxes: [],
});

describe("finding presentation groups", () => {
  it("groups R2 field comparisons without merging their finding identities or evidence", () => {
    const input = [
      displayFinding("r1", "R1_REQUIRED_DETAILS", "supplier.trn"),
      displayFinding("subtotal", "R2_VAT_ARITHMETIC", "totals.subtotal_fils"),
      displayFinding("r4", "R4_POSSIBLE_DUPLICATE", "invoice_number"),
      displayFinding("vat", "R2_VAT_ARITHMETIC", "totals.total_vat_fils"),
      displayFinding("grand-total", "R2_VAT_ARITHMETIC", "totals.grand_total_fils"),
    ];

    const groups = groupFindingsForDisplay(input);
    const arithmetic = groups.find(group => group.rule_id === "R2_VAT_ARITHMETIC");

    expect(groups.map(group => group.rule_id)).toEqual([
      "R1_REQUIRED_DETAILS",
      "R2_VAT_ARITHMETIC",
      "R4_POSSIBLE_DUPLICATE",
    ]);
    expect(arithmetic?.items.map(item => [item.finding.id, item.index])).toEqual([
      ["subtotal", 1],
      ["vat", 3],
      ["grand-total", 4],
    ]);
    expect(arithmetic?.items.map(item => item.finding.field_key)).toEqual([
      "totals.subtotal_fils",
      "totals.total_vat_fils",
      "totals.grand_total_fils",
    ]);
    expect(arithmetic?.items.every(item => input[item.index] === item.finding)).toBe(true);
  });

  it("keeps a single R2 finding as a single display item", () => {
    const finding = displayFinding("vat", "R2_VAT_ARITHMETIC", "totals.total_vat_fils");
    expect(groupFindingsForDisplay([finding])).toEqual([{
      key: "r2-vat-arithmetic",
      rule_id: "R2_VAT_ARITHMETIC",
      items: [{ finding, index: 0 }],
    }]);
  });
});

describe("invoice review geometry", () => {
  it("locates only confirmed open findings on their canonical page", () => {
    const invoice = decodeInvoice(detail());
    expect(overlaysForPage(invoice, 0)).toEqual([]);
    expect(overlaysForPage(invoice, 1).map(item => item.finding.id)).toEqual(["vat"]);
    expect(findingPage(invoice.findings[0])).toBe(1);
    expect(findingPage(invoice.findings[1])).toBeNull();
    expect(findingPage(invoice.findings[2])).toBeNull();
    expect(pageDimensionsMatch(invoice.pages![1], 800, 1000)).toBe(true);
    expect(pageDimensionsMatch(invoice.pages![1], 1000, 800)).toBe(false);
  });
  it("drops out-of-page and conflicting field boxes while retaining textual findings", () => {
    const input = detail();
    input.findings[0].boxes = [{ ...box, page: 2 }, { ...box, field_key: "supplier.trn" }, { ...box, x: .9 }];
    const invoice = decodeInvoice(input);
    expect(invoice.findings[0].boxes).toEqual([]);
    expect(invoice.findings[0].message).toBe("Review VAT");
    expect(invoice.findings[0].evidence).toEqual([{ label: "Recorded VAT", value: "AED 750.00" }]);
  });
  it.each(["index", "size", "mime", "duplicate"] as const)("rejects invalid %s metadata", mode => {
    const input = detail();
    if (mode === "index") input.pages[1].page_index = 3;
    if (mode === "size") input.pages[0].width_px = 0;
    if (mode === "mime") input.pages[0].mime_type = "image/svg+xml";
    if (mode === "duplicate") input.findings[1].id = input.findings[0].id;
    expect(() => decodeInvoice(input)).toThrow(ContractError);
  });
});

describe("private raster transport", () => {
  it("fetches only the requested private page route without redirects", async () => {
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(new Response(new Uint8Array([137,80,78,71,13,10,26,10]), { headers: { "Content-Type": "image/png" } }));
    const api = createHttpApi("https://example.invalid/api/v1", fetcher);
    const result = await api.getInvoicePage("a/b", 1);
    expect(result.type).toBe("image/png");
    expect(fetcher).toHaveBeenCalledWith("https://example.invalid/api/v1/invoices/a%2Fb/pages/1", expect.objectContaining({ cache: "no-store", redirect: "error" }));
  });
  it.each(["image/svg+xml", "application/pdf", "text/html"])("rejects non-raster %s", async mime => {
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(new Response("not a raster", { headers: { "Content-Type": mime } }));
    await expect(createHttpApi("https://example.invalid", fetcher).getInvoicePage("invoice", 0)).rejects.toBeInstanceOf(ContractError);
  });
  it("rejects oversized declared content before decoding", async () => {
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(new Response("x", { headers: { "Content-Type": "image/png", "Content-Length": "20971521" } }));
    await expect(createHttpApi("https://example.invalid", fetcher).getInvoicePage("invoice", 0)).rejects.toBeInstanceOf(ContractError);
  });
});


describe("investigator audit trail contract", () => {
  it("accepts verified bilingual recommendations and redacted tool metadata", () => {
    const input = {
      ...detail(),
      investigations: [{
        finding_id: "vat",
        status: "VERIFIED",
        recommendation_verified: true,
        action: "REQUEST_CORRECTED_INVOICE",
        recommendation_en: "Ask the supplier for a corrected invoice.",
        recommendation_ar: "اطلب من المورد فاتورة مصححة.",
        guard_version: "semantic-v1",
        tool_calls: [{ tool: "vat_calculator", outcome: "found", duration_ms: 12 }],
      }],
    };
    const decoded = decodeInvoice(input);
    expect(decoded.investigations).toEqual(input.investigations);
  });

  it("rejects candidate text when the server did not verify the recommendation", () => {
    const input = {
      ...detail(),
      investigations: [{
        finding_id: "vat",
        status: "MANUAL_REVIEW",
        recommendation_verified: false,
        action: null,
        recommendation_en: "Unverified candidate text",
        recommendation_ar: null,
        guard_version: null,
        tool_calls: [],
      }],
    };
    expect(() => decodeInvoice(input)).toThrow(ContractError);
  });

  it("rejects stale finding references and unknown tool outcomes", () => {
    const staleFinding = {
      ...detail(),
      investigations: [{
        finding_id: "old-finding",
        status: "MANUAL_REVIEW",
        recommendation_verified: false,
        action: null,
        recommendation_en: null,
        recommendation_ar: null,
        guard_version: null,
        tool_calls: [],
      }],
    };
    expect(() => decodeInvoice(staleFinding)).toThrow(ContractError);

    const invalidTool = {
      ...detail(),
      investigations: [{
        finding_id: "vat",
        status: "MANUAL_REVIEW",
        recommendation_verified: false,
        action: null,
        recommendation_en: null,
        recommendation_ar: null,
        guard_version: null,
        tool_calls: [{ tool: "vat_calculator", outcome: "raw_model_text", duration_ms: 12 }],
      }],
    };
    expect(() => decodeInvoice(invalidTool)).toThrow(ContractError);
  });
});


function sourceEvidence() {
  const field = {
    field_key: "invoice_number",
    status: "corroborated",
    confidence_pct: 93,
    explicit_aed: false,
    box: {
      field_key: "invoice_number", page: 0, x: .1, y: .2,
      width: .3, height: .04, confidence: .93,
    },
  };
  const pass = {
    policy_version: "r2-source-gate-v1",
    r2_ready: false,
    table_status: "unsupported",
    fields: [field, {
      field_key: "supplier.trn", status: "not_observed",
      confidence_pct: null, explicit_aed: false, box: null,
    }],
  };
  return {
    policy_version: "r2-source-gate-v1",
    first_pass: pass,
    final_pass: pass,
    ocr_error: null,
    admitted_model_calls: 1,
    retry_outcome: "not_needed_or_unsupported",
  };
}

describe("independent source evidence contract", () => {
  it("decodes redacted per-field corroboration and exact source geometry", () => {
    const input = { ...detail(), source_evidence: sourceEvidence() };
    const decoded = decodeInvoice(input);
    expect(decoded.source_evidence?.final_pass.fields[0]).toMatchObject({
      field_key: "invoice_number",
      status: "corroborated",
      confidence_pct: 93,
      box: { field_key: "invoice_number", page: 0, confidence: .93 },
    });
    expect(decoded.source_evidence?.final_pass.fields[1]).toMatchObject({
      field_key: "supplier.trn",
      status: "not_observed",
      box: null,
    });
  });

  it("rejects a source box for another field or a mismatched OCR score", () => {
    const wrongField = sourceEvidence();
    const field = wrongField.final_pass.fields.find(item => item.field_key === "invoice_number");
    if (!field || !field.box) throw new Error("Expected corroborated source box");
    field.box.field_key = "supplier.trn";
    expect(() => decodeInvoice({ ...detail(), source_evidence: wrongField })).toThrow(ContractError);

    const wrongScore = sourceEvidence();
    const scoreField = wrongScore.final_pass.fields.find(item => item.field_key === "invoice_number");
    if (!scoreField || !scoreField.box) throw new Error("Expected corroborated source box");
    scoreField.box.confidence = .5;
    expect(() => decodeInvoice({ ...detail(), source_evidence: wrongScore })).toThrow(ContractError);
  });

  it("rejects out-of-range OCR scores, duplicate fields and unsupported statuses", () => {
    const wrongRange = sourceEvidence();
    wrongRange.final_pass.fields[0].confidence_pct = 120;
    expect(() => decodeInvoice({ ...detail(), source_evidence: wrongRange })).toThrow(ContractError);

    const duplicate = sourceEvidence();
    duplicate.final_pass.fields.push({ ...duplicate.final_pass.fields[0] });
    expect(() => decodeInvoice({ ...detail(), source_evidence: duplicate })).toThrow(ContractError);

    const invalidStatus = sourceEvidence();
    invalidStatus.final_pass.fields[0].status = "verified_by_ai";
    expect(() => decodeInvoice({ ...detail(), source_evidence: invalidStatus })).toThrow(ContractError);
  });

  it("keeps legacy and mock invoice responses valid without source evidence", () => {
    expect(decodeInvoice(detail()).source_evidence).toBeNull();
  });
});
