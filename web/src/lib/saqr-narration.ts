import type { Batch, InvoiceDetail } from "./api/contracts";
import { batchPresentation } from "./batch-results";
import { overlaysForPage } from "./invoice-review";
import { verifiedSaqrLine } from "./saqr-mood";
import { spokenFinding } from "./saqr-speech";

type Focus = { id: string; page: number };
export type Narration = { line: string; focus: Focus | null };

const invoices = (n: number) => n === 1 ? "1 invoice" : n + " invoices";
const need = (n: number) => n === 1 ? "needs" : "need";

/** Only decoded terminal server state; never infer clearance from zero VAT. */
export function batchNarration(batch: Batch): string | null {
  const view = batchPresentation(batch);
  if (!view.terminal) return null;
  const { all, high, medium, review, failed, clear } = view.counts;
  if (failed === all) return `Processing ended. I couldn't process ${invoices(all)}. Check the failed invoices for recovery options.`;
  if (review === all) return all === 1 ? "This invoice needs manual review before I can confirm the VAT results." : `All ${all} invoices need manual review before I can confirm the VAT results.`;
  if (clear === all) return `I've completed the checks on ${invoices(all)}. No findings were flagged by the configured checks.`;
  const parts = [`Processing has ended for ${invoices(all)}.`];
  const flagged = high + medium;
  if (flagged) parts.push(`${invoices(flagged)} ${need(flagged)} attention for flagged findings.`);
  if (review) parts.push(`${invoices(review)} ${need(review)} manual review.`);
  if (failed) parts.push(`${invoices(failed)} could not be processed.`);
  return parts.join(" ");
}

/** Only display/speak server-verified lines or deterministic status/finding text. */
export function invoiceNarration(invoice: InvoiceDetail): Narration | null {
  if (invoice.status === "NEEDS_MANUAL_REVIEW") return { line: "I couldn't verify all the evidence. Please review the original invoice before taking action.", focus: null };
  if (invoice.status === "FAILED") return { line: "I couldn't process this invoice. Return to the batch to check recovery options.", focus: null };
  if (invoice.status !== "READY") return null;
  const verified = verifiedSaqrLine(invoice);
  if (verified) return { line: verified, focus: spokenFinding(invoice, verified) };
  const candidates = invoice.findings.filter(f => f.status === "OPEN" && f.message.trim()).map(f => {
    const page = (invoice.pages ?? []).find(p => overlaysForPage(invoice, p.page_index).some(entry => entry.finding.id === f.id));
    return { finding: f, focus: page ? { id: f.id, page: page.page_index } : null };
  });
  candidates.sort((a, b) => Number(b.finding.severity === "HIGH") - Number(a.finding.severity === "HIGH") || Number(!!b.focus) - Number(!!a.focus));
  const selected = candidates[0];
  if (selected) return { line: selected.finding.message.trim(), focus: selected.focus };
  return { line: "The configured checks are complete. There are no open findings for this invoice.", focus: null };
}
