import { describe, expect, it } from "vitest";
import { createMockApi } from "@/lib/api/mock";

async function scenario() {
  let now = 0;
  const api = createMockApi(() => now);
  const client = await api.createClient({ display_name: "Synthetic customer" });
  const batch = await api.createBatch(client.id);
  return { api, id: batch.id, advance: (ms: number) => { now += ms; } };
}
const image = () => new File(["synthetic fixture"], "sample.jpg", { type: "image/jpeg" });
describe("mock API", () => {
  it("rejects unknown client and batch", async () => {
    const api = createMockApi();
    await expect(api.createBatch("missing")).rejects.toMatchObject({ status: 404 });
    await expect(api.getBatch("missing")).rejects.toMatchObject({ status: 404 });
  });
  it("loads eight invoices and exposes staged terminal states with server-like risk", async () => {
    const { api, id, advance } = await scenario();
    await api.loadDemo(id);
    expect(await api.getBatch(id)).toMatchObject({ status: "PROCESSING", vat_at_risk_fils: 0, progress: { total: 8, ready: 0 } });
    advance(1200);
    expect(await api.getBatch(id)).toMatchObject({ vat_at_risk_fils: 50000, progress: { ready: 2 } });
    advance(3600);
    const finished = await api.getBatch(id);
    expect(finished).toMatchObject({ status: "COMPLETED_WITH_REVIEW", vat_at_risk_fils: 125000, progress: { total: 8, ready: 6, manual_review: 1, failed: 1 } });
    expect(finished.invoices.map(i => i.status)).toContain("FAILED");
    await expect(api.loadDemo(id)).rejects.toMatchObject({ status: 409 });
  });
  it("enforces cumulative upload limit atomically", async () => {
    const { api, id } = await scenario();
    await api.upload(id, Array.from({ length: 19 }, image));
    await expect(api.upload(id, [image(), image()])).rejects.toMatchObject({ code: "UPLOAD_COUNT_INVALID" });
    expect((await api.getBatch(id)).progress.total).toBe(19);
    await expect(api.upload(id, [image()])).resolves.toMatchObject({ accepted: 1 });
    await expect(api.upload(id, [image()])).rejects.toMatchObject({ status: 400 });
  });
  it("rejects unsupported or empty uploads", async () => {
    const { api, id } = await scenario();
    await expect(api.upload(id, [])).rejects.toMatchObject({ status: 400 });
    await expect(api.upload(id, [new File(["test"], "sample.txt", { type: "text/plain" })])).rejects.toMatchObject({ code: "UPLOAD_TYPE_NOT_ALLOWED" });
    expect((await api.getBatch(id)).progress.total).toBe(0);
  });
  it("never generates fake findings for newly uploaded files", async () => {
    const { api, id, advance } = await scenario();
    const receipt = await api.upload(id, [image()]);
    const invoice = receipt.invoices[0].id;
    expect(await api.getInvoice(invoice)).toMatchObject({ status: "EXTRACTING", findings: [] });
    advance(600);
    expect(await api.getInvoice(invoice)).toMatchObject({ status: "NEEDS_MANUAL_REVIEW", findings: [], saqr: null });
    expect((await api.getBatch(id)).vat_at_risk_fils).toBe(0);
  });
  it("keeps report languages independent and invalidates reports after upload", async () => {
    const { api, id, advance } = await scenario();
    await api.loadDemo(id);
    await expect(api.generateReport(id, "en")).rejects.toMatchObject({ status: 409 });
    advance(4800);
    const en = await api.generateReport(id, "en");
    const ar = await api.generateReport(id, "ar");
    expect(en.body).toContain("Do not send");
    expect(ar.language).toBe("ar");
    expect(en.supplier_notes).toEqual([]);
    expect(ar.supplier_notes).toEqual([]);
    expect(en.body).toContain("Open findings on ready invoices: 2");
    expect(en.body).toContain("No forward-ready supplier notes are included in this report.");
    expect(ar.body).toContain("الملاحظات المفتوحة على الفواتير الجاهزة: 2");
    expect(ar.body).toContain("لا تتضمن هذه النسخة رسائل جاهزة لمتابعة الموردين.");
    expect(en.version).toBe(ar.version);
    expect(en.source_fingerprint).toMatch(/^[0-9a-f]{64}$/);
    expect(ar.source_fingerprint).toBe(en.source_fingerprint);
    expect(en.client_id).toBe((await api.getBatch(id)).client_id);
    expect(await api.getReport(id, "en")).toEqual(en);
    expect(await api.getReport(id, "ar")).toEqual(ar);
    await api.upload(id, [image()]);
    await expect(api.getReport(id, "en")).rejects.toMatchObject({ status: 404 });
  });
  it("honors cancellation and isolates instances", async () => {
    const { api, id } = await scenario();
    const controller = new AbortController();
    controller.abort();
    await expect(api.getBatch(id, controller.signal)).rejects.toMatchObject({ name: "AbortError" });
    await expect(createMockApi().getBatch(id)).rejects.toMatchObject({ status: 404 });
  });
});

describe("client listing", () => {
  it("lists synthetic seeds, prepends new clients and returns copies", async () => {
    const api = createMockApi();
    const initial = await api.listClients();
    expect(initial.length).toBeGreaterThan(0);
    const created = await api.createClient({ display_name: "Newest synthetic" });
    const list = await api.listClients();
    expect(list[0]).toEqual(created);
    list[0].display_name = "mutated copy";
    expect((await api.listClients())[0]).toEqual(created);
    expect(await createMockApi().listClients()).toEqual(initial);
  });
  it("honors aborted client listing", async () => {
    const controller = new AbortController();
    controller.abort();
    await expect(createMockApi().listClients(controller.signal)).rejects.toMatchObject({ name: "AbortError" });
  });
});
