import { describe, expect, it } from "vitest";
import { createMockApi } from "@/lib/api/mock";
import { decodeBatch, decodeReport } from "@/lib/api/decode";
import { canPrepareReport, projectReport, reportClient } from "@/lib/client-report";

async function fixture() {
  let now = 0;
  const api = createMockApi(() => now);
  const client = await api.createClient({ display_name: "Synthetic customer" });
  const other = await api.createClient({ display_name: "Other customer", contact_whatsapp: "+971500000000" });
  const { id } = await api.createBatch(client.id);
  await api.loadDemo(id);
  expect(canPrepareReport(await api.getBatch(id))).toBe(false);
  now = 5000;
  const batch = decodeBatch(await api.getBatch(id));
  const report = decodeReport(await api.generateReport(id, "en"));
  return { batch, client, other, report };
}

describe("client report projection", () => {
  it("uses only the batch's client and follows the backend's empty-notes contract", async () => {
    const { batch, client, other, report } = await fixture();
    expect(reportClient(batch, [other, client])).toEqual(client);
    expect(client.contact_whatsapp).toBeUndefined();
    expect(projectReport(batch, client, report)).toMatchObject({ invoiceCount: 0, supplierCount: 0, groups: [] });
    expect(report.supplier_notes).toEqual([]);
    expect(report.body).toContain("Do not send");
  });
  it("rejects mismatched or missing client and report identities", async () => {
    const { batch, client, other, report } = await fixture();
    expect(() => reportClient(batch, [other])).toThrow();
    expect(() => reportClient({ ...batch, client_id: undefined }, [client])).toThrow();
    expect(() => projectReport(batch, other, report)).toThrow();
    expect(() => projectReport(batch, client, { ...report, client_id: "" })).toThrow();
    expect(() => projectReport(batch, client, { ...report, batch_id: "other" })).toThrow();
  });
  it("rejects duplicates, absent grouping and manual-review invoice references", async () => {
    const { batch, client, report } = await fixture();
    const ready = batch.invoices.find(i => i.status === "READY")!;
    const note = {
      id: "note-fixture", supplier_key: "name:fixture supplier", finding_ids: ["finding-fixture"],
      body: "Synthetic deterministic note fixture",
      follow_up: { supplier_name: "Fixture supplier", invoice_ids: [ready.id], severity: "HIGH" as const, issues: ["Fixture issue"] },
    };
    expect(() => projectReport(batch, client, { ...report, supplier_notes: [note, note] })).toThrow();
    expect(() => projectReport(batch, client, { ...report, supplier_notes: [{ ...note, follow_up: undefined }] })).toThrow();
    const manual = batch.invoices.find(i => i.status === "NEEDS_MANUAL_REVIEW")!;
    expect(() => projectReport(batch, client, { ...report, supplier_notes: [{ ...note, follow_up: { ...note.follow_up!, invoice_ids: [manual.id] } }] })).toThrow();
  });
});
