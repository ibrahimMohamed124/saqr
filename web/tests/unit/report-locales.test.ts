import { describe, expect, it } from "vitest";
import { createMockApi } from "@/lib/api/mock";
import { projectReport, sameReportScope } from "@/lib/client-report";

describe("report locale scope", () => {
  it("requires the same source snapshot identity across EN and AR", async () => {
    let now = 0;
    const api = createMockApi(() => now);
    const client = await api.createClient({ display_name: "Example client" });
    const { id } = await api.createBatch(client.id);
    await api.loadDemo(id);
    now = 5000;
    const batch = await api.getBatch(id);
    const en = await api.generateReport(id, "en");
    const ar = await api.generateReport(id, "ar");
    expect(projectReport(batch, client, ar, "ar").invoiceCount).toBe(0);
    expect(sameReportScope(en, ar)).toBe(true);
    expect(en.version).toBe(ar.version);
    expect(en.source_fingerprint).toBe(ar.source_fingerprint);
    expect(sameReportScope(en, { ...ar, source_fingerprint: "f".repeat(64) })).toBe(false);
    expect(sameReportScope(en, {...ar, client_id: "other"})).toBe(false);
    expect(sameReportScope(en, {...ar, version: ar.version + 1})).toBe(false);
    expect(() => projectReport(batch, client, ar, "en")).toThrow();
  });
});
