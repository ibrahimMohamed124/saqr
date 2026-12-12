"use client";

import { useEffect, useState } from "react";
import { Card } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Skeleton } from "@/components/ui/Loading";
import { getBrowserApi } from "@/lib/api";
import type { FieldBox, InvoiceDetail, InvoicePage } from "@/lib/api/contracts";
import { overlaysForPage, pageDimensionsMatch } from "@/lib/invoice-review";

type PreviewState = { kind: "loading" } | { kind: "image"; url: string } | { kind: "error" };

function PageImage({ invoice, page, selectedFinding, selectedSourceBox }: { invoice: InvoiceDetail; page: InvoicePage; selectedFinding: string | null; selectedSourceBox: FieldBox | null }) {
  const [state, setState] = useState<PreviewState>({ kind: "loading" });
  const [decoded, setDecoded] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    let url: string | undefined;
    void (async () => {
      try {
        const blob = await getBrowserApi().getInvoicePage(invoice.id, page.page_index, controller.signal);
        if (controller.signal.aborted) return;
        if (blob.type !== page.mime_type || !blob.size || blob.size > 20 * 1024 * 1024) throw new Error("Invalid page");
        url = URL.createObjectURL(blob);
        setState({ kind: "image", url });
      } catch {
        if (!controller.signal.aborted) setState({ kind: "error" });
      }
    })();
    return () => {
      controller.abort();
      if (url) URL.revokeObjectURL(url);
    };
  }, [invoice.id, page.page_index, page.mime_type, page.width_px, page.height_px, attempt]);

  function refresh() {
    setDecoded(false);
    setState({ kind: "loading" });
    setAttempt(value => value + 1);
  }

  if (state.kind === "error") return (
    <div className="grid gap-3 py-5" role="alert">
      <p className="text-support text-muted">Document preview is unavailable.</p>
      <Button variant="secondary" onClick={refresh}>Retry preview</Button>
    </div>
  );
  if (state.kind === "loading") return <div role="status" className="grid gap-2"><p className="text-support text-muted">Loading page…</p><Skeleton className="h-56" /></div>;

  const overlays = decoded ? overlaysForPage(invoice, page.page_index) : [];
  return (
    <div className="relative isolate min-w-0 overflow-hidden rounded-icon bg-white" style={{ aspectRatio: `${page.width_px} / ${page.height_px}` }} data-canonical-page={page.page_index}>
      {/* Private, bounded raster blob; Next image optimization must not fetch or cache it. */}
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src={state.url} alt={`Invoice page ${page.page_index + 1}`} width={page.width_px} height={page.height_px}
        className={`block h-full w-full ${decoded ? "" : "opacity-0"}`}
        onLoad={event => {
          const image = event.currentTarget;
          if (pageDimensionsMatch(page, image.naturalWidth, image.naturalHeight)) setDecoded(true);
          else setState({ kind: "error" });
        }}
        onError={() => setState({ kind: "error" })} />
      {!decoded && <span role="status" className="absolute inset-0 grid place-items-center text-support text-muted">Loading page…</span>}
      {overlays.map(({ finding, box }, index) => (
        <span key={finding.id + ":" + index} aria-hidden="true" data-field-overlay="" data-finding-id={finding.id}
          className={`pointer-events-none absolute rounded-[2px] border-2 ${finding.severity === "HIGH" ? "border-risk-high bg-risk-high/15" : "border-risk-medium bg-gold/20"} ${selectedFinding === finding.id ? "ring-2 ring-foreground ring-offset-1" : ""}`}
          style={{ left: `${box.x * 100}%`, top: `${box.y * 100}%`, width: `${box.width * 100}%`, height: `${box.height * 100}%` }} />
      ))}
      {selectedSourceBox && selectedSourceBox.page === page.page_index && (
        <span aria-hidden="true" data-source-evidence-overlay=""
          className="pointer-events-none absolute rounded-[2px] border-2 border-accent bg-surface-accent/30 ring-2 ring-accent ring-offset-1"
          style={{
            left: `${selectedSourceBox.x * 100}%`,
            top: `${selectedSourceBox.y * 100}%`,
            width: `${selectedSourceBox.width * 100}%`,
            height: `${selectedSourceBox.height * 100}%`,
          }} />
      )}
    </div>
  );
}

export function CanonicalPageViewer({ invoice, pageIndex, selectedFinding, selectedSourceBox = null, onPage }: {
  invoice: InvoiceDetail; pageIndex: number; selectedFinding: string | null;
  selectedSourceBox?: FieldBox | null; onPage: (index: number) => void;
}) {
  const pages = invoice.pages ?? [];
  const page = pages[pageIndex];
  return (
    <Card className="grid min-w-0 gap-3">
      <div className="flex min-w-0 items-center justify-between gap-2">
        <h2 className="text-title font-extrabold">Document</h2>
        {page && <p role="status" className="text-label font-semibold text-muted">Page {pageIndex + 1} of {pages.length}</p>}
      </div>
      {page ? <PageImage key={`${invoice.id}:${page.page_index}:${page.width_px}:${page.height_px}:${page.mime_type}`} invoice={invoice} page={page} selectedFinding={selectedFinding} selectedSourceBox={selectedSourceBox} />
        : <p className="py-5 text-support text-muted">Document preview is unavailable.</p>}
      {pages.length > 1 && (
        <div className="grid grid-cols-2 gap-2">
          <Button variant="secondary" className="!px-2 !text-support" aria-label="Previous page" disabled={pageIndex === 0} onClick={() => onPage(pageIndex - 1)}>‹ Previous</Button>
          <Button variant="secondary" className="!px-2 !text-support" aria-label="Next page" disabled={pageIndex >= pages.length - 1} onClick={() => onPage(pageIndex + 1)}>Next ›</Button>
        </div>
      )}
    </Card>
  );
}
