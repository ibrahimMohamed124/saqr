"use client";

import { useRef, useState } from "react";
import { useParams, useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { AppShell } from "@/components/layout/AppShell";
import { BackHeader } from "@/components/layout/BackHeader";
import { SkipLink } from "@/components/layout/SkipLink";
import { Card } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { PrimaryCTALink } from "@/components/ui/PrimaryCTA";
import { Skeleton } from "@/components/ui/Loading";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { CanonicalPageViewer } from "./CanonicalPageViewer";
import { SaqrCallout } from "@/components/saqr/SaqrCallout";
import { invoiceMood } from "@/lib/saqr-mood";
import { getBrowserApi } from "@/lib/api";
import { invoiceQuery, isTerminal } from "@/lib/api/queries";
import type { FieldBox, Finding, InvoiceDetail, InvoiceInvestigation, InvestigationToolName, SourceEvidence } from "@/lib/api/contracts";
import { findingPage, groupFindingsForDisplay } from "@/lib/invoice-review";
import { invoiceNarration } from "@/lib/saqr-narration";
import { ApiError } from "@/lib/api/http";
import { formatMoney } from "@/lib/format-money";

const browserInvoice = { getInvoice: (id: string, signal?: AbortSignal) => getBrowserApi().getInvoice(id, signal) };
const ruleTitles: Record<string, string> = {
  R1_REQUIRED_DETAILS: "Required invoice details",
  R2_VAT_ARITHMETIC: "VAT calculation",
  R3_CHECK_RECORD: "Supporting record",
  R4_POSSIBLE_DUPLICATE: "Possible duplicate",
};

const findingFieldTitles: Record<string, string> = {
  "totals.subtotal_fils": "Subtotal mismatch",
  "totals.total_vat_fils": "VAT total mismatch",
  "totals.grand_total_fils": "Grand total mismatch",
};

const investigationToolLabels: Record<InvestigationToolName, string> = {
  supplier_lookup: "Supplier lookup",
  similar_invoices: "Similar invoices",
  rule_source_lookup: "Rule source lookup",
  vat_calculator: "VAT calculator",
  unknown: "Other tool",
};

function InvestigationAudit({ investigation }: { investigation: InvoiceInvestigation }) {
  const toolOutcomeLabels = {
    found: "Evidence found",
    not_found: "No match",
    unavailable: "Unavailable",
    rejected: "Rejected by safety checks",
    timeout: "Timed out",
    failed: "Failed",
    interrupted: "Interrupted",
  } as const;
  return (
    <section className="grid gap-3 rounded-icon border border-divider p-3" aria-label="AI investigation audit trail">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="text-support font-bold">AI investigation</h4>
        <StatusBadge
          tone={investigation.status === "VERIFIED" ? "neutral" : "medium"}
          label={investigation.status === "VERIFIED" ? "Recommendation verified" : investigation.status === "FAILED" ? "Investigation failed" : "Manual review"}
        />
      </div>
      {investigation.status === "VERIFIED" && investigation.recommendation_verified ? (
        <div className="grid gap-3">
          <div className="grid gap-1">
            <p className="text-label text-muted font-semibold">Verified recommendation</p>
            <p className="text-support break-words">{investigation.recommendation_en}</p>
          </div>
          <div className="grid gap-1" lang="ar" dir="rtl">
            <p className="text-label text-muted font-semibold">التوصية المتحقق منها</p>
            <p className="text-support break-words">{investigation.recommendation_ar}</p>
          </div>
          {investigation.guard_version && (
            <p className="text-label text-muted break-all">Semantic guard: {investigation.guard_version}</p>
          )}
        </div>
      ) : (
        <p className="text-support text-muted">
          {investigation.status === "FAILED"
            ? "The investigation could not be completed. No AI recommendation is being presented."
            : "The recommendation did not pass verification. A human must review the source evidence."}
        </p>
      )}
      {investigation.tool_calls.length > 0 && (
        <div className="grid gap-2">
          <h5 className="text-label font-semibold text-muted">Tool activity</h5>
          <ul className="grid gap-2">
            {investigation.tool_calls.map((call, index) => (
              <li key={index} className="flex flex-wrap items-center justify-between gap-2 text-support">
                <span>{investigationToolLabels[call.tool]}</span>
                <span className="text-muted">
                  {toolOutcomeLabels[call.outcome]}
                  {call.duration_ms !== null ? ` · ${call.duration_ms} ms` : ""}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

function FindingCard({ finding, index, locate, canLocate, investigation, grouped = false }: {
  finding: Finding;
  index: number;
  locate: () => void;
  canLocate: boolean;
  investigation?: InvoiceInvestigation;
  grouped?: boolean;
}) {
  const heading = grouped
    ? findingFieldTitles[finding.field_key ?? ""] ?? "Arithmetic mismatch"
    : `${index + 1}. ${ruleTitles[finding.rule_id] ?? "Invoice finding"}`;
  const content = (
    <div className={grouped
      ? "grid gap-3 border-t border-divider pt-3 first:border-t-0 first:pt-0"
      : "grid gap-3"}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        {grouped
          ? <h4 className="min-w-0 flex-1 break-words text-row font-extrabold">{heading}</h4>
          : <h3 className="min-w-0 flex-1 break-words text-row font-extrabold">{heading}</h3>}
        <StatusBadge tone={finding.status === "ACCEPTED" ? "neutral" : finding.severity === "HIGH" ? "high" : "medium"} label={finding.status === "ACCEPTED" ? "Accepted" : finding.severity === "HIGH" ? "High" : "Medium"} />
      </div>
      <p className="break-words text-body">{finding.message}</p>
      {!!finding.evidence?.length && <dl className="grid gap-2 rounded-icon bg-background p-3">
        {finding.evidence.map((item, i) => <div key={i} className="grid min-w-0 gap-1"><dt className="break-words text-label font-semibold text-muted">{item.label}</dt><dd className="break-words text-support font-bold"><bdi>{item.value}</bdi></dd></div>)}
      </dl>}
      {finding.source_ref && <p className="break-all text-label text-muted">Source: {finding.source_ref}</p>}
      {finding.ruleset_version && <p className="break-all text-label text-muted">Ruleset: {finding.ruleset_version}</p>}
      {investigation && <InvestigationAudit investigation={investigation} />}
      {canLocate ? <Button variant="secondary" aria-label={`Locate finding ${index + 1}`} onClick={locate}>Locate on invoice</Button>
        : finding.status === "OPEN" && <p className="text-support text-muted">No confirmed location in the document.</p>}
    </div>
  );
  return grouped ? content : <Card className="grid gap-3">{content}</Card>;
}

function ReviewFields({ invoice }: { invoice: InvoiceDetail }) {
  const extraction = invoice.extraction;
  const text = (value: unknown) => typeof value === "string" && value.trim() ? value : null;
  const supplier = extraction?.supplier;
  const seller = supplier && typeof supplier === "object" && !Array.isArray(supplier) ? supplier as Record<string, unknown> : null;
  const money = (value: unknown) => extraction?.currency === "AED" && typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? formatMoney(value) : null;
  const fields = [
    ["Invoice number", text(extraction?.invoice_number)],
    ["Invoice date", text(extraction?.invoice_date)],
    ["Supplier", text(seller?.name)],
    ["Supplier TRN", text(seller?.trn)],
    ["Recorded VAT", money(extraction?.total_vat_fils)],
    ["Grand total", money(extraction?.grand_total_fils)],
  ];
  return <Card className="grid gap-3">
    <h2 className="text-title font-extrabold">Extracted information</h2>
    <p className="text-support text-muted">Unverified readings — compare with the original document.</p>
    <dl className="grid gap-2">
      {fields.map(([label, value]) => <div key={label} className="grid gap-1 border-b border-divider pb-2 last:border-b-0 last:pb-0">
        <dt className="text-label font-semibold text-muted">{label}</dt>
        <dd className="break-words text-support font-bold"><bdi>{value ?? "Not verified"}</bdi></dd>
      </div>)}
    </dl>
  </Card>;
}

const sourceFieldLabels: Record<string, string> = {
  invoice_number: "Invoice number",
  invoice_date: "Invoice date",
  "supplier.name": "Supplier name",
  "buyer.name": "Buyer name",
  "supplier.address": "Supplier address",
  "buyer.address": "Buyer address",
  "supplier.trn": "Supplier TRN",
  "buyer.trn": "Buyer TRN",
  subtotal_fils: "Subtotal",
  total_vat_fils: "Total VAT",
  grand_total_fils: "Grand total",
};

const sourceStatusLabels = {
  corroborated: "OCR agrees with extracted value",
  missing: "No extracted value to corroborate",
  not_observed: "Extracted value not independently located",
  conflict: "OCR found a different value",
  ambiguous: "Multiple matching source lines",
  low_confidence: "OCR score below threshold",
} as const;

const tableStatusLabels = {
  corroborated: "Line-item table corroborated",
  unsupported: "Table layout not supported",
  conflict: "Line-item table differs",
  low_confidence: "Table OCR score below threshold",
} as const;

function SourceEvidenceAudit({
  evidence,
  onLocate,
}: {
  evidence: SourceEvidence;
  onLocate: (box: FieldBox) => void;
}) {
  const firstByField = new Map(evidence.first_pass.fields.map(item => [item.field_key, item]));
  const retryLabels = {
    not_needed_or_unsupported: "No retry required or layout unsupported",
    budget_exhausted: "Retry not admitted: processing budget exhausted",
    completed: "Targeted reread completed",
    failed: "Targeted reread failed",
  } as const;
  const ocrErrorLabels = {
    OCR_UNAVAILABLE: "Tesseract unavailable",
    OCR_TIMEOUT: "Tesseract timed out",
    OCR_INVALID_OUTPUT: "Tesseract returned invalid output",
  } as const;
  return (
    <Card className="grid gap-3" aria-label="Independent OCR evidence">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-title font-extrabold">Independent OCR evidence</h2>
        <StatusBadge
          tone={evidence.final_pass.r2_ready ? "neutral" : "medium"}
          label={evidence.final_pass.r2_ready ? "Source gate passed" : "Manual review required"}
        />
      </div>
      <p className="text-support text-muted">
        Tesseract independently checks the extracted fields against the original page. It does not decide whether the invoice is legally valid.
      </p>
      <div className="grid gap-1 text-support">
        <p><span className="font-semibold">Line-item table:</span> {tableStatusLabels[evidence.final_pass.table_status]}</p>
        <p><span className="font-semibold">OCR engine:</span> {evidence.ocr_error ? ocrErrorLabels[evidence.ocr_error] : "Available"}</p>
        <p><span className="font-semibold">Processing calls:</span> {evidence.admitted_model_calls}</p>
        <p><span className="font-semibold">Reread:</span> {retryLabels[evidence.retry_outcome]}</p>
      </div>
      <ul className="grid gap-3">
        {evidence.final_pass.fields.map(field => {
          const first = firstByField.get(field.field_key);
          const changed = !!first && first.status !== field.status;
          const sourceBox = field.box;
          return (
            <li key={field.field_key} className="grid min-w-0 gap-2 border-t border-divider pt-3 first:border-t-0 first:pt-0">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <p className="text-support font-bold">{sourceFieldLabels[field.field_key]}</p>
                <StatusBadge
                  tone={field.status === "corroborated" ? "neutral" : "medium"}
                  label={sourceStatusLabels[field.status]}
                />
              </div>
              <div className="flex flex-wrap items-center justify-between gap-2 text-label text-muted">
                <span>
                  {field.confidence_pct !== null
                    ? `Tesseract line score: ${field.confidence_pct.toFixed(0)}%`
                    : "No unique OCR line score"}
                </span>
                {field.explicit_aed && <span>Currency marker corroborated: AED</span>}
              </div>
              {changed && first && (
                <p className="text-label text-muted">
                  First pass: {sourceStatusLabels[first.status]} · Final pass: {sourceStatusLabels[field.status]}
                </p>
              )}
              {sourceBox && (
                <Button variant="secondary" className="justify-self-start"
                  onClick={() => onLocate(sourceBox)}>
                  Locate source on page {sourceBox.page + 1}
                </Button>
              )}
            </li>
          );
        })}
      </ul>
      <p className="text-label text-muted">
        Tesseract line scores are OCR engine confidence scores, not calibrated probabilities. Missing or conflicting evidence is never presented as verified.
      </p>
    </Card>
  );
}
function ReviewContent({ invoice }: { invoice: InvoiceDetail }) {
  const [pageIndex, setPageIndex] = useState(0);
  const [selected, setSelected] = useState<string | null>(null);
  const [selectedSourceBox, setSelectedSourceBox] = useState<FieldBox | null>(null);
  const viewer = useRef<HTMLDivElement>(null);
  const effectivePage = Math.min(pageIndex, Math.max(0, (invoice.pages?.length ?? 1) - 1));
  const ready = invoice.status === "READY";
  const narration = invoiceNarration(invoice);
  const findingGroups = groupFindingsForDisplay(invoice.findings);
  const manual = invoice.status === "NEEDS_MANUAL_REVIEW";
  const failed = invoice.status === "FAILED";
  const title = manual ? "Needs review" : failed ? "Processing failed" : ready ? "Invoice detail" : "Checking invoice";
  return (
    <section className="grid min-w-0 content-start gap-5" aria-labelledby="invoice-title">
      <div className="grid min-w-0 gap-1">
        <h1 id="invoice-title" className="text-page font-extrabold tracking-[-0.03em]">{title}</h1>
        {invoice.invoice_number && <p className="break-words text-support text-muted"><bdi>{invoice.invoice_number}</bdi></p>}
        {manual && <p className="text-support text-muted">Some information could not be verified. Check the source document before taking action.</p>}
        {failed && <p className="text-support text-muted">This invoice could not be processed. Return to the batch for available recovery actions.</p>}
        {!isTerminal(invoice.status) && <p role="status" className="text-support text-muted">Checking in progress. Results will update when available.</p>}
      </div>
      {narration && <SaqrCallout key={invoice.id + ":" + narration.line} mood={invoiceMood(invoice)} line={narration.line} onSpeak={() => {
        const target = narration.focus;
        if (target) { setPageIndex(target.page); setSelected(target.id); setSelectedSourceBox(null); }
      }}/>}
      {manual && invoice.receipt_totals && <Card aria-labelledby="receipt-totals-title" className="grid gap-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="receipt-totals-title" className="text-title font-extrabold">Receipt totals read</h2>
          <span className="rounded-pill bg-surface-accent px-3 py-1 text-label font-bold">
            {invoice.receipt_totals.sum_matches ? "Printed sum matches" : "Printed sum differs"}
          </span>
        </div>
        <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-support">
          <dt className="text-muted">Subtotal</dt><dd className="text-end font-semibold">{formatMoney(invoice.receipt_totals.subtotal_fils)}</dd>
          <dt className="text-muted">VAT ({(invoice.receipt_totals.rate_bps / 100).toFixed(2)}% printed)</dt><dd className="text-end font-semibold">{formatMoney(invoice.receipt_totals.vat_fils)}</dd>
          <dt className="font-bold">Total</dt><dd className="text-end font-bold">{formatMoney(invoice.receipt_totals.total_fils)}</dd>
        </dl>
        <p className="text-label text-muted">This checks the printed summary only. The invoice still needs manual review.</p>
      </Card>}
      <div ref={viewer} className="min-w-0">
        <CanonicalPageViewer invoice={invoice} pageIndex={effectivePage} selectedFinding={selected} selectedSourceBox={selectedSourceBox} onPage={index => {
          setPageIndex(index); setSelected(null); setSelectedSourceBox(null);
        }} />
      </div>
      {manual && <ReviewFields invoice={invoice} />}
      {invoice.source_evidence && (
        <SourceEvidenceAudit evidence={invoice.source_evidence} onLocate={box => {
          setPageIndex(box.page);
          setSelected(null);
          setSelectedSourceBox(box);
          viewer.current?.scrollIntoView({ block: "start", behavior: "auto" });
        }} />
      )}
      <section aria-labelledby="findings-title" className="grid min-w-0 gap-3">
        <h2 id="findings-title" className="text-title font-extrabold">Findings</h2>
        {ready && invoice.findings.length ? findingGroups.map(group => {
          const groupedR2 = group.rule_id === "R2_VAT_ARITHMETIC" && group.items.length > 1;
          const cards = group.items.map(({ finding, index }) => {
            const target = findingPage(finding);
            const canLocate = target !== null && !!invoice.pages?.some(page => page.page_index === target) && finding.field_key !== null;
            const investigation = (invoice.investigations ?? []).find(item => item.finding_id === finding.id);
            return <FindingCard key={finding.id} finding={finding} index={index} grouped={groupedR2}
              canLocate={canLocate} investigation={investigation} locate={() => {
                if (target !== null) { setPageIndex(target); setSelected(finding.id); setSelectedSourceBox(null); viewer.current?.scrollIntoView({ block: "start", behavior: "auto" }); }
              }} />;
          });
          return groupedR2 ? (
            <Card key={group.key} className="grid gap-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-row font-extrabold">VAT calculation</h3>
                <span className="text-label text-muted">{group.items.length} separate comparisons</span>
              </div>
              <p className="text-support text-muted">
                Related subtotal, VAT and grand-total checks are grouped here. Each comparison keeps its own evidence, severity and review status.
              </p>
              <div className="grid gap-3">{cards}</div>
            </Card>
          ) : cards;
        }) : <Card><p className="text-support text-muted">{ready ? "No findings were returned for this invoice." : "Verified findings are not available."}</p></Card>}
      </section>
    </section>
  );
}

function InvoicePage({ invoiceId, requestedBatch, isDemo }: { invoiceId: string; requestedBatch: string | null; isDemo: boolean }) {
  const query = useQuery(invoiceQuery(browserInvoice, invoiceId));
  const invoice = query.data;
  const mismatched = !!invoice?.batch_id && !!requestedBatch && invoice.batch_id !== requestedBatch;
  const batchId = invoice?.batch_id;
  const href = batchId ? "/batches/" + encodeURIComponent(batchId) + (isDemo && batchId === requestedBatch ? "?demo=1" : "") : "/";
  const missing = query.error instanceof ApiError && query.error.status === 404;
  const error = query.isError || mismatched;
  return (
    <AppShell header={<><SkipLink label="Skip to main content" /><BackHeader href={href} backLabel={batchId ? "Back to batch" : "Back to welcome"} title="Saqr." eyebrow="Invoice review" /></>}
      footer={<PrimaryCTALink href={href}>{batchId ? "Return to batch" : "Back to home"}</PrimaryCTALink>}>
      {query.isPending && <Card role="status" className="grid gap-3"><p>Loading invoice…</p><Skeleton className="h-56" /></Card>}
      {error && <Card role="alert" className="grid gap-3">
        <p className="text-row font-bold text-risk-high">{missing || mismatched ? "Invoice is no longer available." : "Couldn’t load the invoice."}</p>
        {!missing && !mismatched && <Button variant="secondary" onClick={() => void query.refetch()} disabled={query.isFetching}>Retry</Button>}
      </Card>}
      {invoice && !error && <ReviewContent key={invoice.id + ":" + invoice.status} invoice={invoice} />}
    </AppShell>
  );
}

export function InvoiceReview() {
  const { invoiceId } = useParams<{ invoiceId: string }>();
  const search = useSearchParams();
  return <InvoicePage key={invoiceId} invoiceId={invoiceId} requestedBatch={search.get("batch")} isDemo={search.get("demo") === "1"} />;
}
