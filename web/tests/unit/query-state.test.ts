import { describe, expect, it } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import { batchPollInterval, batchQuery, clientsQuery, invoiceQuery, isTerminal, queryKeys, reportQuery } from "@/lib/api/queries";
import type { Batch, InvoiceStatus } from "@/lib/api/contracts";
import { createMockApi } from "@/lib/api/mock";
import { formatMoney } from "@/lib/format-money";
import { localeDirection, localeTag } from "@/lib/locale";

function batchWith(...statuses: InvoiceStatus[]): Batch {
  return { id: "batch", status: "PROCESSING", currency: "AED", progress: { total: statuses.length, ready: 0, manual_review: 0, failed: 0 }, vat_at_risk_fils: 0, invoices: statuses.map((status, index) => ({ id: String(index), invoice_number: null, status, risk_level: null, input_vat_fils: null })) };
}
describe("query state", () => {
  it.each(["READY", "NEEDS_MANUAL_REVIEW", "FAILED"] as const)("treats %s as terminal", status => expect(isTerminal(status)).toBe(true));
  it.each(["UPLOADED", "EXTRACTING", "VALIDATING", "CHECKING_RULES", "INVESTIGATING"] as const)("polls while %s is active", status => {
    expect(isTerminal(status)).toBe(false);
    expect(batchPollInterval(batchWith("READY", status))).toBe(1000);
  });
  it("stops for all terminal, empty and absent batches", () => {
    expect(batchPollInterval(batchWith("READY", "FAILED", "NEEDS_MANUAL_REVIEW"))).toBe(false);
    expect(batchPollInterval(batchWith())).toBe(false);
    expect(batchPollInterval(undefined)).toBe(false);
  });
  it("isolates batch, invoice and report locale cache entries", () => {
    const client = new QueryClient();
    client.setQueryData(queryKeys.batch("1"), "batch");
    client.setQueryData(queryKeys.invoice("1"), "invoice");
    client.setQueryData(queryKeys.report("1", "en"), "English");
    client.setQueryData(queryKeys.report("1", "ar"), "Arabic");
    expect(client.getQueryData(queryKeys.batch("2"))).toBeUndefined();
    expect(client.getQueryData(queryKeys.batch("1"))).toBe("batch");
    expect(client.getQueryData(queryKeys.invoice("1"))).toBe("invoice");
    expect(client.getQueryData(queryKeys.report("1", "en"))).toBe("English");
    expect(client.getQueryData(queryKeys.report("1", "ar"))).toBe("Arabic");
    client.clear();
  });
  it("fetches through actual query options and disables background polling", async () => {
    const api = createMockApi(() => 0);
    const customer = await api.createClient({ display_name: "Example" });
    const { id } = await api.createBatch(customer.id);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    try {
      const options = batchQuery(api, id);
      expect(options.refetchIntervalInBackground).toBe(false);
      expect(batchQuery(api, "").enabled).toBe(false);
      expect(batchQuery(api, undefined).enabled).toBe(false);
      expect(invoiceQuery(api, undefined).enabled).toBe(false);
      expect(reportQuery(api, undefined, "en").enabled).toBe(false);
      const result = await client.fetchQuery(options);
      expect(result.id).toBe(id);
      expect(client.getQueryData(queryKeys.batch(id))).toEqual(result);
    } finally { client.clear(); }
  });
});
describe("presentation helpers", () => {
  it.each([0, 1, 123456])("formats integer fils %s as AED", fils => {
    const expected = new Intl.NumberFormat("en-AE", { style: "currency", currency: "AED", minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(fils / 100);
    expect(formatMoney(fils)).toBe(expected);
  });
  it("uses Arabic locale and handles absent money", () => {
    expect(formatMoney(123456, "ar")).toBe(new Intl.NumberFormat("ar-AE", { style: "currency", currency: "AED", minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(1234.56));
    expect(formatMoney(null)).toBe("—");
    expect(localeDirection("ar")).toBe("rtl");
    expect(localeDirection("en")).toBe("ltr");
    expect(localeTag("ar")).toBe("ar-AE");
  });
  it.each([-1, 0.5, NaN, Infinity, Number.MAX_SAFE_INTEGER + 1])("rejects invalid fils %s", fils => expect(() => formatMoney(fils)).toThrow(RangeError));
});

it("keeps client-list data in the shared query cache and invalidates it after create", async () => {
  const api = createMockApi();
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  try {
    const initial = await cache.fetchQuery(clientsQuery(api));
    const created = await api.createClient({ display_name: "New synthetic" });
    await cache.invalidateQueries({ queryKey: queryKeys.clients() });
    const updated = await cache.fetchQuery(clientsQuery(api));
    expect(updated).toHaveLength(initial.length + 1);
    expect(updated[0]).toEqual(created);
  } finally { cache.clear(); }
});
