import type { Batch, Client, ClientReport, Locale, SupplierFollowUp } from "./api/contracts";
import { ContractError } from "./api/decode";

export function canPrepareReport(batch: Batch): boolean {
  return (batch.status === "COMPLETED" || batch.status === "COMPLETED_WITH_REVIEW")
    && batch.progress.ready > 0;
}

export function reportClient(batch: Batch, clients: Client[]): Client {
  const matches = clients.filter(client => batch.client_id && client.id === batch.client_id);
  if (matches.length !== 1) throw new ContractError("report recipient");
  return matches[0];
}

export function projectReport(batch: Batch, client: Client, report: ClientReport, locale: Locale = "en") {
  if (!canPrepareReport(batch) || !batch.client_id || client.id !== batch.client_id
      || report.batch_id !== batch.id || report.client_id !== client.id
      || report.language !== locale || !report.id.trim() || !report.body.trim()) {
    throw new ContractError("report scope");
  }
  const eligible = new Set(batch.invoices.filter(i => i.status === "READY" &&
    (i.risk_level === "HIGH" || i.risk_level === "MEDIUM")).map(i => i.id));
  const invoices = new Set<string>(), suppliers = new Set<string>(), findings = new Set<string>(), notes = new Set<string>();
  const groups: (SupplierFollowUp & { key: string; body: string })[] = [];
  for (const note of report.supplier_notes) {
    const f = note.follow_up;
    if (!f || !note.id.trim() || !note.supplier_key.trim() || !note.body.trim()
        || notes.has(note.id) || suppliers.has(note.supplier_key)
        || !f.supplier_name.trim() || !f.invoice_ids.length || !f.issues.length
        || !note.finding_ids.length || f.issues.some(issue => !issue.trim())
        || (f.severity !== "HIGH" && f.severity !== "MEDIUM")) {
      throw new ContractError("report follow-up");
    }
    for (const id of f.invoice_ids) {
      if (!eligible.has(id) || invoices.has(id)) throw new ContractError("report invoice scope");
      invoices.add(id);
    }
    for (const id of note.finding_ids) {
      if (!id.trim() || findings.has(id)) throw new ContractError("report finding identity");
      findings.add(id);
    }
    notes.add(note.id);
    suppliers.add(note.supplier_key);
    groups.push({ ...f, key: note.supplier_key, body: note.body });
  }
  return { invoiceCount: invoices.size, supplierCount: suppliers.size, groups };
}

/** Structural scope parity only; backend A.05 owns semantic and numeric verification. */
export function sameReportScope(en: ClientReport, ar: ClientReport): boolean {
  if (en.language !== "en" || ar.language !== "ar" || en.batch_id !== ar.batch_id
      || en.client_id !== ar.client_id || en.is_demo !== ar.is_demo
      || en.version !== ar.version || en.source_fingerprint !== ar.source_fingerprint
      || en.id === ar.id) return false;
  const signature = (report: ClientReport) => JSON.stringify(report.supplier_notes.map(n => [
    n.supplier_key, [...n.finding_ids].sort(), [...(n.follow_up?.invoice_ids ?? [])].sort(), n.follow_up?.severity,
  ]).sort((a,b) => String(a[0]).localeCompare(String(b[0]))));
  return signature(en) === signature(ar);
}
