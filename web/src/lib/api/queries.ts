import { queryOptions } from "@tanstack/react-query";
import { ContractError } from "./decode";
import type { Batch, InvoiceStatus, Locale, SaqrApi } from "./contracts";

const terminal = new Set<InvoiceStatus>(["READY", "NEEDS_MANUAL_REVIEW", "FAILED"]);
export function isTerminal(status: InvoiceStatus): boolean { return terminal.has(status); }
export function batchPollInterval(batch: Batch | undefined): number | false {
  if (!batch || batch.invoices.length === 0) return false;
  return batch.invoices.some(invoice => !isTerminal(invoice.status)) ? 1000 : false;
}

export const queryKeys = {
  clients: () => ["clients"] as const,
  batch: (id: string) => ["batch", id] as const,
  invoice: (id: string) => ["invoice", id] as const,
  reports: (id: string) => ["report", id] as const,
  report: (id: string, locale: Locale) => ["report", id, locale] as const,
};

function usableId(id: string | null | undefined): string {
  return typeof id === "string" ? id : "";
}

export function clientsQuery(api: Pick<SaqrApi, "listClients">) {
  return queryOptions({ queryKey: queryKeys.clients(), queryFn: ({ signal }) => api.listClients(signal) });
}

export function batchQuery(api: Pick<SaqrApi, "getBatch">, id: string | null | undefined) {
  const batchId = usableId(id);
  return queryOptions({
    queryKey: queryKeys.batch(batchId),
    queryFn: async ({ signal }) => {
      if (!batchId) throw new ContractError("batch identity");
      const batch = await api.getBatch(batchId, signal);
      if (batch.id !== batchId) throw new ContractError("batch identity");
      return batch;
    },
    refetchInterval: query => query.state.status === "error" ? false : batchPollInterval(query.state.data),
    refetchIntervalInBackground: false,
    enabled: batchId.length > 0,
  });
}
export function invoiceQuery(api: Pick<SaqrApi, "getInvoice">, id: string | null | undefined) {
  const invoiceId = usableId(id);
  return queryOptions({
    queryKey: queryKeys.invoice(invoiceId),
    queryFn: async ({ signal }) => {
      if (!invoiceId) throw new ContractError("invoice identity");
      const detail = await api.getInvoice(invoiceId, signal);
      if (detail.id !== invoiceId) throw new ContractError("invoice identity");
      return detail;
    },
    enabled: invoiceId.length > 0,
    refetchInterval: query => query.state.status !== "error" && query.state.data && !isTerminal(query.state.data.status) ? 1000 : false,
    refetchIntervalInBackground: false,
  });
}
export function reportQuery(api: SaqrApi, id: string | null | undefined, locale: Locale) {
  const batchId = usableId(id);
  return queryOptions({
    queryKey: queryKeys.report(batchId, locale),
    queryFn: ({ signal }) => {
      if (!batchId) throw new ContractError("report batch identity");
      return api.getReport(batchId, locale, signal);
    },
    enabled: batchId.length > 0,
  });
}
