import { describe, expect, it } from "vitest";
import { createMockApi } from "@/lib/api/mock";
import { demoWhatsAppMessage, demoWhatsAppUrl, normalizeTestPhone } from "@/lib/demo-whatsapp";

async function fixture() {
  let now = 0;
  const api = createMockApi(() => now);
  const client = await api.createClient({ display_name: "Private test client name", contact_whatsapp: "+12025550123" });
  const { id } = await api.createBatch(client.id);
  await api.loadDemo(id); now = 5000;
  const en = await api.generateReport(id, "en");
  const ar = await api.generateReport(id, "ar");
  return { client, en, ar };
}

describe("synthetic WhatsApp rehearsal", () => {
  it("allows only the exact mock demonstration, never arbitrary report text", async () => {
    const { client, en, ar } = await fixture();
    const message = demoWhatsAppMessage(en, client, "mock", true)!;
    expect(message).toContain("SAQR DEMO");
    expect(message).toContain("No supplier follow-up messages are included.");
    for (const report of [en, ar]) {
      const payload = demoWhatsAppMessage(report, client, "mock", true)!;
      for (const note of report.supplier_notes) {
        expect(payload).not.toContain(note.body);
        expect(payload).not.toContain(note.follow_up!.supplier_name);
      }
    }
    expect(message).not.toContain(client.display_name);
    expect(demoWhatsAppMessage(ar, client, "mock", true)).toContain("تجربة صقر");
    expect(demoWhatsAppMessage(en, client, "live", true)).toBeNull();
    expect(demoWhatsAppMessage(en, client, "mock", false)).toBeNull();
    expect(demoWhatsAppMessage({ ...en, is_demo: false }, client, "mock", true)).toBeNull();
    expect(demoWhatsAppMessage({ ...en, body: en.body + "private content" }, client, "mock", true)).toBeNull();
    expect(demoWhatsAppMessage(en, { ...client, id: "other" }, "mock", true)).toBeNull();
    expect(demoWhatsAppMessage({ ...en, supplier_notes: [] }, client, "mock", true)).not.toBeNull();
    expect(demoWhatsAppMessage({ ...en, supplier_notes: [{
      id: "unexpected", supplier_key: "supplier", finding_ids: ["finding"], body: "Private supplier note",
    }] }, client, "mock", true)).toBeNull();
  });
  it("requires explicit international number and confirmation, generates only static test message", async () => {
    const { client, en } = await fixture();
    expect(normalizeTestPhone("2025550123")).toBeNull();
    expect(normalizeTestPhone("+1 (202) 555-0123")).toBe("+12025550123");
    expect(demoWhatsAppUrl("en", "+12025550123", false)).toBeNull();
    expect(demoWhatsAppUrl("en", "invalid", true)).toBeNull();
    const url = new URL(demoWhatsAppUrl("en", "+12025550123", true)!);
    expect(url.hostname).toBe("wa.me");
    expect(url.pathname).toBe("/12025550123");
    expect(url.searchParams.get("text")).toBe(demoWhatsAppMessage(en, client, "mock", true));
  });
});
