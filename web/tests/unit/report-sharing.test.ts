import { describe, expect, it } from "vitest";
import { reportDestinations, sharingEnabled } from "@/lib/report-sharing";
import type { Client, ClientReport } from "@/lib/api/contracts";

const client: Client = { id: "client-1", display_name: "Example client", contact_whatsapp: "+971 50 000 0000", contact_email: "accounts@example.invalid" };
const report: ClientReport = { id: "report-1", client_id: client.id, batch_id: "batch-1", language: "en", version: 1, source_fingerprint: "a".repeat(64), is_current: true, status: "DRAFT", is_demo: false, body: "Reviewed A & B\nInvoice 123", supplier_notes: [] };

describe("report sharing", () => {
  it("keeps live handoff disabled even if the environment flag is set", () => {
    expect(sharingEnabled(report, client, "live", "true", false)).toBe(false);
    expect(sharingEnabled(report, client, "live", undefined, false)).toBe(false);
    expect(sharingEnabled(report, client, "mock", "true", false)).toBe(false);
    expect(sharingEnabled(report, client, "live", "true", true)).toBe(false);
    expect(sharingEnabled({ ...report, is_demo: true }, client, "live", "true", false)).toBe(false);
    expect(sharingEnabled(report, { ...client, id: "other" }, "live", "true", false)).toBe(false);
  });
  it("encodes exactly the selected report body for the scoped recipient, never supplier notes", () => {
    const note = { id: "note-1", supplier_key: "supplier-1", finding_ids: ["finding-1"], body: "Supplier-specific instructions." };
    const d = reportDestinations(client, { ...report, supplier_notes: [note] });
    expect(new URL(d.whatsapp!).pathname).toBe("/971500000000");
    expect(new URL(d.whatsapp!).searchParams.get("text")).toBe(report.body);
    expect(d.email).toContain(encodeURIComponent(report.body));
    expect(new URL(d.whatsapp!).searchParams.get("text")).not.toContain(note.body);
    expect(d.email).not.toContain(encodeURIComponent(note.body));
    expect(reportDestinations({ ...client, id: "other" }, report)).toEqual({ whatsapp: null, email: null });
    expect(reportDestinations({ ...client, contact_whatsapp: "0500000000", contact_email: "invalid address" }, report)).toEqual({ whatsapp: null, email: null });
  });
});
