"use client";

import { useRef, useState } from "react";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AppShell } from "@/components/layout/AppShell";
import { BackHeader } from "@/components/layout/BackHeader";
import { SkipLink } from "@/components/layout/SkipLink";
import { Card } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { PrimaryCTALink } from "@/components/ui/PrimaryCTA";
import { Skeleton } from "@/components/ui/Loading";
import { StatusBadge, type StatusTone } from "@/components/ui/StatusBadge";
import { ProgressBar } from "@/components/ui/ProgressBar";
import { Saqr } from "@/components/saqr/Saqr";
import { SaqrCallout } from "@/components/saqr/SaqrCallout";
import { batchNarration } from "@/lib/saqr-narration";
import { batchMood } from "@/lib/saqr-mood";
import { getBrowserApi } from "@/lib/api";
import { ApiError } from "@/lib/api/http";
import { batchQuery, queryKeys } from "@/lib/api/queries";
import { formatMoney } from "@/lib/format-money";
import { MAX_BATCH_INVOICES, type InvoiceSummary } from "@/lib/api/contracts";
import { batchFilters, batchPresentation, selectInvoices, type BatchFilter } from "@/lib/batch-results";
import { createRetryController, RetryError } from "@/lib/processing-retry";
import { canPrepareReport } from "@/lib/client-report";

const browserBatch = { getBatch: (id: string, signal?: AbortSignal) => getBrowserApi().getBatch(id, signal) };

function invoiceState(invoice: InvoiceSummary): { tone: StatusTone; label: string; mark: string; detail: string } {
  switch (invoice.status) {
    case "FAILED": return { tone: "failed", label: "Failed", mark: "!", detail: "Processing failed" };
    case "NEEDS_MANUAL_REVIEW": return { tone: "review", label: "Needs review", mark: "?", detail: "Evidence needs review" };
    case "READY":
      if (invoice.risk_level === "HIGH") return { tone: "high", label: "High", mark: "!", detail: "Action required" };
      if (invoice.risk_level === "MEDIUM") return { tone: "medium", label: "Medium", mark: "?", detail: "Check findings" };
      return { tone: "clear", label: "Clear", mark: "✓", detail: "Checks completed" };
    case "UPLOADED": return { tone: "neutral", label: "Waiting", mark: "·", detail: "Queued" };
    case "EXTRACTING": return { tone: "processing", label: "Checking", mark: "·", detail: "Reading invoice" };
    case "VALIDATING": return { tone: "processing", label: "Checking", mark: "·", detail: "Verifying extracted data" };
    case "CHECKING_RULES": return { tone: "processing", label: "Checking", mark: "·", detail: "Checking VAT rules" };
    case "INVESTIGATING": return { tone: "processing", label: "Checking", mark: "·", detail: "Investigating findings" };
  }
}

const stamp: Record<StatusTone, string> = {
  failed: "bg-risk-high text-primary-foreground", high: "bg-risk-high text-primary-foreground",
  medium: "bg-risk-medium text-primary-foreground", clear: "bg-risk-clear text-primary-foreground",
  review: "bg-review text-primary-foreground", neutral: "bg-muted text-primary-foreground",
  processing: "bg-foreground text-primary-foreground",
};

export function InvoiceStatusRow({ invoice, index, href, onRetry, retryDisabled = false, retrying = false }: {
  invoice: InvoiceSummary; index: number; href?: string; onRetry?: () => void; retryDisabled?: boolean; retrying?: boolean;
}) {
  const state = invoiceState(invoice);
  const title = invoice.invoice_number ?? "Invoice " + (index + 1);
  const canRetry = invoice.status === "FAILED" && invoice.retryable === true && onRetry !== undefined;
  const content = (
    <Card className="flex min-w-0 items-center gap-3 !p-3">
      <div aria-hidden="true" className="relative flex h-[52px] w-[46px] shrink-0 flex-col justify-center gap-1 rounded-icon bg-background px-2">
        <span className="h-0.5 rounded-pill bg-border" />
        <span className="h-0.5 rounded-pill bg-border" />
        <span className="h-0.5 w-2/3 rounded-pill bg-border" />
        <span className={`absolute bottom-0 end-0 grid size-5 place-items-center rounded-pill border-2 border-surface text-label ${stamp[state.tone]}`}>{state.mark}</span>
      </div>
      <div className="min-w-0 flex-1">
        <p className="break-words text-row font-bold">{canRetry && href ? <Link href={href} aria-label={`Open ${title}`} className="inline-block min-h-11 content-center underline underline-offset-2"><bdi>{title}</bdi></Link> : <bdi>{title}</bdi>}</p>
        <p className="break-words text-support text-muted">{state.detail}</p>
      </div>
      {canRetry
        ? <Button variant="secondary" className="shrink-0 !px-3 !text-label" aria-label={`Retry ${title}`} disabled={retryDisabled} onClick={onRetry}>{retrying ? "Retrying…" : "Retry"}</Button>
        : <StatusBadge tone={state.tone} label={state.label} />}
    </Card>
  );
  return href && !canRetry ? <Link href={href} aria-label={`Open ${title}`} className="block min-w-0 rounded-card focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus">{content}</Link> : content;
}

const phaseLabels = {
  empty: "No invoices",
  processing: "Checking invoices",
  complete: "Processing complete",
  review: "Completed with review",
  failed: "Processing failed",
} as const;

function BatchPage({ batchId, isDemo }: { batchId: string; isDemo: boolean }) {
  const [retrying, setRetrying] = useState<string | null>(null);
  const options = batchQuery(browserBatch, batchId);
  const query = useQuery({ ...options, refetchInterval: retrying ? false : options.refetchInterval });
  const cache = useQueryClient();
  const batch = query.data;
  const missing = !batchId || (query.error instanceof ApiError && query.error.status === 404);
  const view = batch ? batchPresentation(batch) : null;
  const narration = batch && !retrying ? batchNarration(batch) : null;
  const [filter, setFilter] = useState<BatchFilter>("all");
  const [retry] = useState(createRetryController);
  const retryLock = useRef(false);
  const [locked, setLocked] = useState<readonly string[]>([]);
  const [retryError, setRetryError] = useState<string | null>(null);

  async function retryInvoice(id: string) {
    if (retryLock.current || locked.includes(id)) return;
    retryLock.current = true;
    setRetrying(id);
    setRetryError(null);
    try {
      // Cancel stale poll responses before the write, then publish only a fresh server read.
      await cache.cancelQueries({ queryKey: queryKeys.batch(batchId), exact: true });
      const updated = await retry(getBrowserApi(), batchId, id);
      await cache.cancelQueries({ queryKey: queryKeys.batch(batchId), exact: true });
      cache.setQueryData(queryKeys.batch(batchId), updated);
    } catch (error) {
      if (error instanceof RetryError && error.uncertain) setLocked(previous => [...previous, id]);
      setRetryError(error instanceof RetryError ? error.message : "Couldn’t confirm the retry.");
    } finally {
      // A lost write response can still have changed server state.
      await Promise.all([
        cache.invalidateQueries({ queryKey: queryKeys.batch(batchId), exact: true }),
        cache.invalidateQueries({ queryKey: queryKeys.invoice(id), exact: true }),
        cache.invalidateQueries({ queryKey: queryKeys.reports(batchId) }),
      ]);
      retryLock.current = false;
      setRetrying(null);
    }
  }

  const canAdd = !isDemo && batch && !query.isError && !retrying && locked.length === 0
    && (view?.terminal || batch.progress.total === 0) && batch.progress.total < MAX_BATCH_INVOICES;
  const canReport = batch && !query.isError && !retrying && locked.length === 0 && canPrepareReport(batch);
  const batchPath = "/batches/" + encodeURIComponent(batchId);
  const footer = missing ? <PrimaryCTALink href="/">Back to home</PrimaryCTALink>
    : canReport ? <PrimaryCTALink href={batchPath + "/report" + (isDemo ? "?demo=1" : "")}>Report to client</PrimaryCTALink>
    : canAdd ? <PrimaryCTALink href={batchPath + "/scan"}>Add invoices</PrimaryCTALink>
    : undefined;

  return (
    <AppShell
      header={<><SkipLink label="Skip to main content" /><BackHeader href="/" backLabel="Back to welcome" title="Saqr." eyebrow={isDemo ? "Demo batch" : "Invoice batch"} /></>}
      footer={footer}
    >
      <section aria-labelledby="batch-title" className="grid min-w-0 content-start gap-5">
        <h1 id="batch-title" className="text-page font-extrabold tracking-[-0.03em]">{view?.terminal && !query.isError ? "Batch results" : "Batch progress"}</h1>
        {query.isPending && !missing && <Card role="status" className="grid gap-3"><p className="text-support text-muted">Loading invoices…</p><Skeleton className="h-32" /><Skeleton className="h-16" /></Card>}
        {(query.isError || missing) && (
          <Card role="alert" className="grid gap-3">
            <p className="text-row font-bold text-risk-high">{missing ? "This batch link is invalid or no longer available." : "Couldn’t load the batch."}</p>
            {!missing && <Button variant="secondary" disabled={query.isFetching || retrying !== null} onClick={() => void query.refetch()}>Retry</Button>}
          </Card>
        )}
        {batch && view && !query.isError && (
          <>
            <div className="grid min-w-0 gap-3">
              <section aria-label="Batch VAT at risk" className="grid min-h-[168px] min-w-0 content-start gap-3 rounded-tile bg-foreground p-5 text-primary-foreground">
                <p className="text-support font-bold text-accent-soft">{view.terminal ? "VAT at risk" : "VAT at risk so far"}</p>
                <div className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0" role="group" aria-label={formatMoney(batch.vat_at_risk_fils)}>
                  <span className="text-title font-bold text-accent-soft" aria-hidden="true">AED</span>
                  <span className="min-w-0 break-all text-metric font-extrabold tabular-nums" aria-hidden="true">{formatMoney(batch.vat_at_risk_fils).replace("AED", "").trim()}</span>
                </div>
                <div className={`grid min-w-0 items-center gap-2 ${narration ? "grid-cols-1" : "grid-cols-[minmax(0,1fr)_80px]"}`}>
                  <p role="status" className="flex w-fit max-w-full items-center gap-2 rounded-pill bg-white/10 px-3 py-2 text-label font-bold"><span aria-hidden="true" className="size-2 shrink-0 rounded-pill bg-gold" />{phaseLabels[view.phase]}</p>
                  {!narration && <Saqr mood={batchMood(batch)} size={80} />}
                </div>
                {view.unknownRiskAmount && <p className="text-support text-accent-soft">{view.unquantified === null ? "Some flagged invoices have unknown VAT amounts." : `${view.unquantified} flagged invoice${view.unquantified === 1 ? "" : "s"} with unquantified VAT.`}</p>}
                {view.terminal && (batch.progress.manual_review + batch.progress.failed > 0) && <p className="text-support text-accent-soft">Review and failed invoices are not confirmed clear.</p>}
              </section>
              <div className="grid min-w-0 grid-cols-2 gap-3">
                <Card className="grid content-start gap-2 !rounded-tile">
                  <p className="text-number font-extrabold tabular-nums">{view.processed}/{batch.progress.total}</p>
                  {batch.progress.total > 0 ? <ProgressBar label="Processed" value={view.processed} max={batch.progress.total} /> : <p className="text-support font-semibold text-muted">Processed</p>}
                </Card>
                <Card className={`grid content-start gap-2 !rounded-tile ${view.attention > 0 ? "!border-transparent !bg-risk-high-surface !text-risk-high" : ""}`}>
                  <p className="text-number font-extrabold tabular-nums">{view.attention}</p>
                  <p className="text-support font-semibold">Need attention</p>
                </Card>
              </div>
            </div>
            {narration && <SaqrCallout key={batch.id} mood={batchMood(batch)} line={narration} autoPlay />}
            {retryError && (
              <Card className="grid gap-3" role="alert">
                <p className="text-support font-semibold text-risk-high">{retryError}</p>
                <Button variant="secondary" disabled={query.isFetching || retrying !== null} onClick={() => void query.refetch()}>Refresh batch</Button>
              </Card>
            )}
            {canReport && canAdd && <Link href={batchPath + "/scan"} className="min-h-11 content-center text-center font-bold underline underline-offset-4">Add invoices</Link>}
            <section aria-labelledby="invoice-list-title" className="grid min-w-0 gap-3">
              <h2 id="invoice-list-title" className="text-title font-extrabold">Invoices</h2>
              {batch.invoices.length > 0 && (
                <div role="group" aria-label="Filter invoices" data-scroll-row className="saqr-filter-row flex min-w-0 gap-2 overflow-x-auto py-1">
                  {batchFilters.map(item => (
                    <button key={item.id} type="button" aria-pressed={filter === item.id} aria-label={`${item.label} (${view.counts[item.id]})`}
                      className={`flex min-h-[var(--saqr-touch-target)] shrink-0 items-center gap-2 rounded-pill border px-3 text-label font-bold focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus ${filter === item.id ? "border-foreground bg-foreground text-primary-foreground" : "border-muted bg-surface text-foreground"}`}
                      onClick={() => setFilter(item.id)}>
                      {item.label}<span className={`rounded-pill px-1.5 py-0.5 tabular-nums ${filter === item.id ? "bg-white/20" : "bg-background"}`}>{view.counts[item.id]}</span>
                    </button>
                  ))}
                </div>
              )}
              <ul aria-label="Invoice results" className="grid min-w-0 list-none gap-2.5 p-0">
                {selectInvoices(batch, filter).map(({ invoice, index }) => (
                  <li key={invoice.id} className="min-w-0">
                    <InvoiceStatusRow invoice={invoice} index={index} href={"/invoices/" + encodeURIComponent(invoice.id) + "?batch=" + encodeURIComponent(batchId) + (isDemo ? "&demo=1" : "")} onRetry={() => void retryInvoice(invoice.id)}
                      retryDisabled={retrying !== null || locked.includes(invoice.id)} retrying={retrying === invoice.id} />
                  </li>
                ))}
              </ul>
              {view.counts[filter] === 0 && <Card><p className="text-support text-muted">{batch.invoices.length ? "No invoices match this filter." : "No invoices in this batch."}</p></Card>}
            </section>
          </>
        )}
      </section>
    </AppShell>
  );
}

export function BatchProgress() {
  const params = useParams<{ batchId?: string }>();
  const batchId = typeof params.batchId === "string" ? params.batchId : "";
  const isDemo = useSearchParams().get("demo") === "1";
  return <BatchPage key={batchId} batchId={batchId} isDemo={isDemo} />;
}
