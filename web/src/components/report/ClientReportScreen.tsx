"use client";

import { useRef, useState } from "react";
import { useParams, useSearchParams } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AppShell } from "@/components/layout/AppShell";
import { BackHeader } from "@/components/layout/BackHeader";
import { SkipLink } from "@/components/layout/SkipLink";
import { Card } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { PrimaryCTA } from "@/components/ui/PrimaryCTA";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { getBrowserApi } from "@/lib/api";
import type { Client, Locale } from "@/lib/api/contracts";
import { isDefinitivePreparationFailure, isReportMissing, isReportStale } from "@/lib/report-preparation";
import { batchQuery, clientsQuery, queryKeys } from "@/lib/api/queries";
import { canPrepareReport, projectReport, reportClient, sameReportScope } from "@/lib/client-report";
import { MessagePreview, previewLabels } from "./MessagePreview";

const browserBatch = { getBatch: (id: string, signal?: AbortSignal) => getBrowserApi().getBatch(id, signal) };
const browserClients = { listClients: (signal?: AbortSignal) => getBrowserApi().listClients(signal) };

function Recipient({ client }: { client: Client }) {
  const phone = client.contact_whatsapp?.trim();
  const email = client.contact_email?.trim();
  return <Card className="grid gap-3">
    <p className="text-label font-bold text-muted">Send to</p>
    <div className="flex min-w-0 items-center gap-3">
      <span aria-hidden="true" className="grid size-11 shrink-0 place-items-center rounded-icon bg-surface-accent">
        <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"><path d="M3 21h18M5 21V5h9v16M14 9h5v12M8 8h3M8 12h3M8 16h3"/></svg>
      </span>
      <div className="min-w-0 flex-1">
        <p className="break-words text-row font-bold">{client.display_name}</p>
        {client.contact_name?.trim() && <p className="break-words text-support text-muted">{client.contact_name}</p>}
      </div>
    </div>
    <div className="grid gap-1 border-t border-divider pt-3 text-support text-muted">
      {phone && <p className="break-all"><bdi>{phone}</bdi></p>}
      {!phone && email && <p className="break-all"><bdi>{email}</bdi></p>}
      {!phone && !email && <p>No contact details provided.</p>}
    </div>
  </Card>;
}

function ReportPage({ batchId, demo }: { batchId: string; demo: boolean }) {
  const cache = useQueryClient();
  const [preparing, setPreparing] = useState(false);
  const [uncertainLocales, setUncertainLocales] = useState<Locale[]>([]);
  const [rejectedLocales, setRejectedLocales] = useState<Locale[]>([]);
  const [selectedLocale, setSelectedLocale] = useState<Locale>("en");
  const [preview, setPreview] = useState(false);
  const locked = useRef(false);
  const locale = preview ? selectedLocale : "en";
  const uncertain = uncertainLocales.includes(locale);
  const rejected = rejectedLocales.includes(locale);
  const labels = previewLabels[locale];
  const batch = useQuery({ ...batchQuery(browserBatch, batchId), refetchOnMount: "always" });
  const eligible = !!batch.data && !batch.isError && !batch.isFetching && canPrepareReport(batch.data);
  const clients = useQuery({ ...clientsQuery(browserClients), enabled: eligible && !!batch.data?.client_id, refetchOnMount: "always" });
  let client: Client | undefined;
  if (eligible && batch.data && clients.data && !clients.isError && !clients.isFetching) {
    try { client = reportClient(batch.data, clients.data); } catch { /* Fail closed on ambiguous recipient. */ }
  }
  const english = useQuery({
    queryKey: queryKeys.report(batchId, "en"),
    queryFn: ({ signal }) => getBrowserApi().getReport(batchId, "en", signal),
    enabled: !!client, retry: false, refetchOnMount: "always", refetchOnWindowFocus: false, refetchOnReconnect: false,
  });
  const arabic = useQuery({
    queryKey: queryKeys.report(batchId, "ar"),
    queryFn: ({ signal }) => getBrowserApi().getReport(batchId, "ar", signal),
    enabled: !!client && preview && locale === "ar", retry: false, refetchOnMount: "always", refetchOnWindowFocus: false, refetchOnReconnect: false,
  });
  const report = locale === "ar" ? arabic : english;
  let view: ReturnType<typeof projectReport> | undefined;
  if (client && batch.data && report.data && !report.isError && !report.isFetching) {
    try {
      if (locale === "ar") {
        if (!english.data || english.isError || english.isFetching || !sameReportScope(english.data, report.data)) throw new Error("Report locale mismatch");
        projectReport(batch.data, client, english.data, "en");
      }
      view = projectReport(batch.data, client, report.data, locale);
    } catch { /* Never display malformed or unscoped report. */ }
  }
  const missing = !report.isFetching && isReportMissing(report.error);
  const stale = !report.isFetching && isReportStale(report.error);
  const needsPreparation = missing || stale;
  const batchPath = "/batches/" + encodeURIComponent(batchId) + (demo ? "?demo=1" : "");

  async function refreshReport() {
    // A read that started before the write settled is not reconciliation evidence.
    await cache.cancelQueries({ queryKey: queryKeys.report(batchId, locale), exact: true });
    const result = await report.refetch({ throwOnError: false });
    if (result.isSuccess || (result.isError && (isReportMissing(result.error) || isReportStale(result.error)))) {
      setUncertainLocales(previous => previous.filter(value => value !== locale));
    }
  }

  async function prepare() {
    if (locked.current || uncertain || !client || !needsPreparation || !eligible) return;
    locked.current = true;
    setPreparing(true);
    setRejectedLocales(previous => previous.filter(value => value !== locale));
    let writeStarted = false;
    try {
      const api = getBrowserApi();
      const fresh = await api.getBatch(batchId);
      if (fresh.id !== batchId || !canPrepareReport(fresh)) throw new Error("Batch changed");
      const recipient = reportClient(fresh, await api.listClients());
      if (recipient.id !== client.id) throw new Error("Recipient changed");
      writeStarted = true;
      const generated = await api.generateReport(batchId, locale);
      projectReport(fresh, recipient, generated, locale);
      if (locale === "ar" && (!english.data || !sameReportScope(english.data, generated))) throw new Error("Report locale mismatch");
      cache.setQueryData(queryKeys.batch(batchId), fresh);
      cache.setQueryData(queryKeys.report(batchId, locale), generated);
    } catch (error) {
      if (isDefinitivePreparationFailure(error, writeStarted)) {
        setRejectedLocales(previous => previous.includes(locale) ? previous : [...previous, locale]);
      } else {
        // A lost response may hide a successful write. Never automatically replay.
        setUncertainLocales(previous => previous.includes(locale) ? previous : [...previous, locale]);
      }
      await refreshReport();
    } finally {
      locked.current = false;
      setPreparing(false);
    }
  }
  const invalidBatchId = batchId.length === 0;
  const pending = !invalidBatchId && (batch.isPending || batch.isFetching || (eligible && !!batch.data?.client_id && (clients.isPending || clients.isFetching)) || (!!client && (report.isPending || report.isFetching)));
  const footer = view && !preview ? <PrimaryCTA onClick={() => { setSelectedLocale("en"); setPreview(true); }}>Preview report</PrimaryCTA>
    : client && needsPreparation && !uncertain ? <PrimaryCTA disabled={preparing} onClick={() => void prepare()}>{preparing ? labels.preparing : labels.prepare}</PrimaryCTA> : undefined;

  return <AppShell header={<><SkipLink label="Skip to main content" /><div className="flex min-w-0 items-center gap-2"><div className="min-w-0 flex-1"><BackHeader href={batchPath} backLabel={preview ? "Back to client report" : "Back to batch results"} title={preview ? labels.header : "Client report"} eyebrow={preview ? "Client report" : "Batch results"} onBack={preview ? event => { event.preventDefault(); if (!preparing) setPreview(false); } : undefined}/></div>{preview ? <div role="group" aria-label="Report language" className="flex shrink-0 gap-1 rounded-pill bg-surface p-1" dir="ltr">
      {(["en", "ar"] as const).map(lang => <button key={lang} type="button" aria-pressed={locale === lang} disabled={preparing} onClick={() => setSelectedLocale(lang)} className={`min-h-11 min-w-11 rounded-pill px-2 text-label font-extrabold focus-visible:outline-2 focus-visible:outline-focus ${locale === lang ? "bg-foreground text-primary-foreground" : "text-foreground"}`}>{lang.toUpperCase()}</button>)}
    </div> : <span className="shrink-0 text-wordmark font-extrabold">Saqr.</span>}</div></>} footer={footer}>
    <section className="grid min-w-0 content-start gap-5" aria-labelledby="report-title" lang={locale} dir={locale === "ar" ? "rtl" : "ltr"}>
      <h1 id="report-title" className="text-page font-extrabold tracking-[-0.03em]">{preview ? labels.title : "Report to client"}</h1>
      {pending && <Card role="status"><p className="text-support text-muted">{labels.loading}</p></Card>}
      {!pending && (batch.isError || invalidBatchId) && <Card role="alert" className="grid gap-3"><p>{labels.batchError}</p>{!invalidBatchId && <Button variant="secondary" onClick={() => void batch.refetch()}>{labels.retry}</Button>}</Card>}
      {!pending && !batch.isError && !eligible && <Card><p className="text-support">{labels.ineligible}</p></Card>}
      {!pending && eligible && !client && <Card role="alert" className="grid gap-3"><p>{labels.clientError}</p><Button variant="secondary" onClick={() => void Promise.all([batch.refetch(), clients.refetch()])}>{labels.refresh}</Button></Card>}
      {client && !preview && <Recipient client={client}/>}
      {client && !pending && !preparing && !view && uncertain && <Card role="alert" className="grid gap-3"><p>{labels.uncertain}</p><Button variant="secondary" onClick={() => void refreshReport()}>{labels.refreshReport}</Button></Card>}
      {client && !pending && !preparing && !view && !uncertain && !needsPreparation && <Card role="alert" className="grid gap-3"><p>{rejected ? labels.prepareRejected : labels.reportError}</p><Button variant="secondary" onClick={() => void refreshReport()}>{labels.refreshReport}</Button></Card>}
      {client && !pending && !preparing && !view && !uncertain && needsPreparation && <Card role={rejected ? "alert" : undefined}><p className="text-support text-muted">{rejected ? labels.prepareRejected : stale ? (locale === "ar" ? "تغيرت نتائج المعالجة. أعد إعداد التقرير الحالي." : "Batch results changed. Prepare the current report.") : labels.prepareHint}</p></Card>}
      {view && !preview && <>
        <section aria-label="Action required" className="grid gap-3 rounded-tile bg-foreground p-5 text-primary-foreground">
          <p className="text-support font-bold text-accent-soft">Action required</p>
          <dl className="grid grid-cols-2 gap-3">
            <div><dt className="text-support text-accent-soft">Invoices</dt><dd className="text-metric font-extrabold tabular-nums">{view.invoiceCount}</dd></div>
            <div><dt className="text-support text-accent-soft">Suppliers</dt><dd className="text-metric font-extrabold tabular-nums">{view.supplierCount}</dd></div>
          </dl>
        </section>
        <section aria-labelledby="supplier-title" className="grid min-w-0 gap-3">
          <h2 id="supplier-title" className="text-title font-extrabold">Supplier follow-ups</h2>
          {view.groups.length === 0 && <Card><p className="text-support text-muted">No supplier follow-ups in this report.</p></Card>}
          <ul aria-label="Supplier follow-ups" className="grid min-w-0 list-none gap-3 p-0">
            {view.groups.map(group => <li key={group.key} className="min-w-0"><Card className="grid gap-3">
              <div className="flex min-w-0 items-start gap-2"><div className="min-w-0 flex-1"><p className="break-words text-row font-bold">{group.supplier_name}</p><p className="text-support text-muted">{group.invoice_ids.length} {group.invoice_ids.length === 1 ? "invoice" : "invoices"}</p></div><StatusBadge tone={group.severity === "HIGH" ? "high" : "medium"} label={group.severity === "HIGH" ? "High" : "Medium"}/></div>
              <ul className="grid list-none gap-2 border-t border-divider pt-3">{group.issues.map((issue, i) => <li key={i} className="flex min-w-0 gap-2 text-support"><span aria-hidden="true">•</span><span className="min-w-0 break-words">{issue}</span></li>)}</ul>
            </Card></li>)}
          </ul>
        </section>
      </>}
      {preview && client && view && report.data && <MessagePreview key={report.data.id} client={client} report={report.data} groups={view.groups} demo={demo}/>}

    </section>
  </AppShell>;
}

export function ClientReportScreen() {
  const params = useParams<{ batchId?: string }>();
  const batchId = typeof params.batchId === "string" ? params.batchId : "";
  const demo = useSearchParams().get("demo") === "1";
  return <ReportPage key={batchId} batchId={batchId} demo={demo}/>;
}
