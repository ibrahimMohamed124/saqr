"use client";

import { useEffect, useRef, useState, type ChangeEvent, type MouseEvent } from "react";
import { useParams, useRouter } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AppShell } from "@/components/layout/AppShell";
import { BackHeader } from "@/components/layout/BackHeader";
import { SkipLink } from "@/components/layout/SkipLink";
import { Button, IconButton } from "@/components/ui/Button";
import { PrimaryCTA, PrimaryCTALink } from "@/components/ui/PrimaryCTA";
import { Card } from "@/components/ui/Card";
import { Skeleton } from "@/components/ui/Loading";
import { Saqr } from "@/components/saqr/Saqr";
import { SaqrCallout } from "@/components/saqr/SaqrCallout";
import { livePreviewEnabled, type PreviewResult } from "@/lib/live-scan-preview";
import { getBrowserApi } from "@/lib/api";
import { ApiError } from "@/lib/api/http";
import { batchQuery, queryKeys } from "@/lib/api/queries";
import { submitUpload, UploadFailure, type UploadPhase } from "@/lib/upload-pipeline";
import { MAX_BATCH_INVOICES, type Batch } from "@/lib/api/contracts";
import { formatMoney } from "@/lib/format-money";
import { acceptedCapture, captureFrame, type CameraFailure } from "@/lib/camera";
import { useCamera } from "./useCamera";
import { LiveScanPreview } from "./LiveScanPreview";
import { CapturedFiles, type CapturedFile } from "./CapturedFiles";

const browserBatch = { getBatch: (id: string, signal?: AbortSignal) => getBrowserApi().getBatch(id, signal) };

function BlockedMessage({ reason }: { reason: CameraFailure | "paused" }) {
  const message: Record<CameraFailure | "paused", string> = {
    denied: "Allow camera access in your browser settings to scan invoices.",
    busy: "Close other apps using your camera, then try again.",
    unavailable: "Your browser or device could not provide a camera.",
    insecure: "Open Saqr over HTTPS to use your camera.",
    paused: "Your camera is paused. Reopen it when you are ready.",
  };
  return (
    <>
      <div className="grid min-h-[220px] place-items-center" aria-hidden="true">
        <div className="grid size-48 place-items-center rounded-pill bg-surface-accent">
          <Saqr mood="wave" className="max-w-[10rem]" />
        </div>
      </div>
      <div className="grid gap-2">
        <h1 className="text-page font-extrabold tracking-[-0.03em]">{reason === "paused" ? "Camera paused" : "Camera blocked"}</h1>
        <p className="text-support text-muted">{message[reason]}</p>
      </div>
      <Card className="grid gap-2">
        <h2 className="text-title font-extrabold">Scan an invoice</h2>
        <p className="text-support">Check camera permissions, then try again. You can also take a photo or choose an existing image or PDF.</p>
      </Card>
    </>
  );
}

function ScanGuide() {
  return <div aria-hidden="true" className="saqr-camera-guide">
    <span className="saqr-camera-corner" /><span className="saqr-camera-corner" />
    <span className="saqr-camera-corner" /><span className="saqr-camera-corner" />
    <span className="absolute inset-x-0 top-1/2 h-px bg-scan-frame" />
  </div>;
}

function ScanSession({ batch }: { batch: Batch }) {
  const { videoRef, state: cameraState, retry: retryCamera } = useCamera();
  const router = useRouter();
  const cache = useQueryClient();
  const uploadLock = useRef(false);
  const uploadAbort = useRef<AbortController | null>(null);
  const [uploadState, setUploadState] = useState<"idle" | UploadPhase | "uncertain" | "confirmed">("idle");
  const editingLocked = uploadState !== "idle";
  const [files, setFiles] = useState<CapturedFile[]>([]);
  const filesRef = useRef<CapturedFile[]>([]);
  const nextId = useRef(0);
  const busy = useRef(false);
  const mounted = useRef(true);
  const [capturing, setCapturing] = useState(false);
  const [previewEnabled, setPreviewEnabled] = useState(false);
  const [previewReaction, setPreviewReaction] = useState<PreviewResult | null>(null);
  const previewHeld = previewReaction !== null;
  const liveMode = livePreviewEnabled(process.env.NEXT_PUBLIC_API_MODE, process.env.NEXT_PUBLIC_LIVE_SCAN_PREVIEW_ENABLED);
  const [error, setError] = useState("");
  const regularPicker = useRef<HTMLInputElement>(null);
  const nativePicker = useRef<HTMLInputElement>(null);
  const remaining = Math.max(0, MAX_BATCH_INVOICES - batch.progress.total - files.length);
  const blocked = cameraState.phase === "blocked" || cameraState.phase === "paused";

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; uploadAbort.current?.abort(); };
  }, []);

  useEffect(() => {
    if (!files.length) return;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [files.length]);

  function addFiles(incoming: File[]) {
    if (!incoming.length || !mounted.current || uploadLock.current) return false;
    if (incoming.some(file => !acceptedCapture(file))) {
      setError("Choose a nonempty image or PDF.");
      return false;
    }
    if (batch.progress.total + filesRef.current.length + incoming.length > MAX_BATCH_INVOICES) {
      setError("You can add up to 20 invoices per batch.");
      return false;
    }
    setError("");
    const updated = [...filesRef.current, ...incoming.map(file => ({ id: ++nextId.current, file }))];
    filesRef.current = updated;
    setFiles(updated);
    return true;
  }

  function pick(event: ChangeEvent<HTMLInputElement>) {
    const incoming = Array.from(event.target.files ?? []);
    event.target.value = "";
    addFiles(incoming);
  }

  function remove(id: number) {
    if (uploadLock.current) return;
    const updated = filesRef.current.filter(item => item.id !== id);
    filesRef.current = updated;
    setFiles(updated);
    setError("");
  }

  async function takePhoto() {
    const video = videoRef.current;
    if (!video || cameraState.phase !== "live" || previewHeld || busy.current || uploadLock.current || remaining === 0) return;
    busy.current = true;
    setCapturing(true);
    try {
      addFiles([await captureFrame(video)]);
    } catch {
      if (mounted.current) setError("Couldn’t capture a photo. Try again or choose a file.");
    } finally {
      busy.current = false;
      if (mounted.current) setCapturing(false);
    }
  }

  async function startChecking() {
    if (uploadLock.current || busy.current || !filesRef.current.length) return;
    uploadLock.current = true;
    const controller = new AbortController();
    uploadAbort.current = controller;
    setError("");
    setUploadState("preparing");
    try {
      await submitUpload(getBrowserApi(), batch.id, filesRef.current.map(item => item.file), phase => {
        if (mounted.current) setUploadState(phase);
      }, controller.signal);
      if (mounted.current) {
        filesRef.current = [];
        setFiles([]);
        setUploadState("confirmed");
        router.push("/batches/" + encodeURIComponent(batch.id));
      }
    } catch (failure) {
      const uploadFailure = failure instanceof UploadFailure ? failure : null;
      const uncertain = uploadFailure?.kind === "uncertain";
      if (!uncertain) uploadLock.current = false;
      if (mounted.current) {
        if (uploadFailure && uploadFailure.acceptedFileCount > 0) {
          // Earlier sequential chunks have confirmed receipts; remove only those files
          // from the local retry queue so a retry cannot duplicate accepted invoices.
          const remainingFiles = filesRef.current.slice(uploadFailure.acceptedFileCount);
          filesRef.current = remainingFiles;
          setFiles(remainingFiles);
        }
        setUploadState(uncertain ? "uncertain" : "idle");
        setError(uploadFailure ? uploadFailure.message : "Couldn’t prepare the batch. Try again.");
      }
    } finally {
      uploadAbort.current = null;
      void cache.invalidateQueries({ queryKey: queryKeys.batch(batch.id) });
      void cache.invalidateQueries({ queryKey: queryKeys.reports(batch.id) });
    }
  }

  function guardLeave(event: MouseEvent<HTMLAnchorElement>) {
    if (uploadState === "preparing" || uploadState === "uploading" || uploadState === "confirmed") {
      event.preventDefault();
      return;
    }
    if (filesRef.current.length && !window.confirm("Leave this batch and discard captured files?")) {
      event.preventDefault();
    }
  }

  const fileInputs = (
    <>
      <input ref={regularPicker} type="file" accept="image/*,application/pdf" multiple hidden disabled={editingLocked} aria-label="Choose photos or PDFs" onChange={pick} />
      <input ref={nativePicker} type="file" accept="image/*" capture="environment" hidden disabled={editingLocked} aria-label="Native camera" onChange={pick} />
    </>
  );
  const progressHref = "/batches/" + encodeURIComponent(batch.id);
  const review = uploadState === "uncertain"
    ? <PrimaryCTALink href={progressHref}>View batch</PrimaryCTALink>
    : batch.progress.total > 0 && files.length === 0 && uploadState === "idle"
      ? <PrimaryCTALink href={progressHref}>Review batch</PrimaryCTALink>
      : <PrimaryCTA disabled={editingLocked || capturing || !files.length || batch.progress.total + files.length > MAX_BATCH_INVOICES} onClick={() => void startChecking()}>
          {uploadState === "preparing" ? "Preparing files…" : uploadState === "uploading" ? "Uploading…" : uploadState === "confirmed" ? "Opening batch…" : "Start checking"}
        </PrimaryCTA>;
  const captures = (
    <>
      {error && <p role="alert" className="text-support font-semibold text-risk-high">{error}</p>}
      <CapturedFiles files={files} onRemove={remove} disabled={editingLocked} />
      {files.some(item => item.file.type === "application/pdf") && <p className="text-support text-muted">Use a separate file for each invoice.</p>}
      {remaining === 0 && <p className="text-support text-muted">Batch limit reached.</p>}
      {review}
    </>
  );

  const header = <><SkipLink label="Skip to main content" /><BackHeader href="/clients" backLabel="Back to clients" title="Saqr." eyebrow="Invoice batch" tone={blocked ? "light" : "dark"} onBack={guardLeave} /></>;

  // Keep native input elements mounted across camera permission and visibility changes.
  // A file dialog may still be open when the camera transitions to its fallback UI.
  return (
    <AppShell header={header} variant={blocked ? "standard" : "camera"}>
      {fileInputs}
      {blocked ? (
        <section className="grid min-w-0 content-start gap-5">
          <BlockedMessage reason={cameraState.phase === "blocked" ? cameraState.reason : "paused"} />
          <div className="grid gap-2">
            <PrimaryCTA disabled={editingLocked} onClick={retryCamera}>Try again</PrimaryCTA>
            <Button variant="secondary" disabled={editingLocked || remaining === 0} onClick={() => nativePicker.current?.click()}>Take photo instead</Button>
            <Button variant="secondary" disabled={editingLocked || remaining === 0} onClick={() => regularPicker.current?.click()}>Choose files</Button>
          </div>
          {captures}
        </section>
      ) : (
        <div className="min-w-0 bg-camera text-primary-foreground">
          <div className="saqr-camera-controls grid min-w-0 gap-3 py-4">
            <h1 className="text-title font-extrabold">Scan invoices</h1>
            <div className="flex min-w-0 flex-wrap items-end justify-between gap-2">
              <div className="min-w-0">
                <p className="text-label font-bold text-accent-soft">VAT at risk</p>
                <p className="break-words text-number font-extrabold tabular-nums">{formatMoney(batch.vat_at_risk_fils)}</p>
              </div>
              <p className="text-support font-bold tabular-nums">{batch.progress.total + files.length}/{MAX_BATCH_INVOICES}</p>
            </div>
          </div>
          <div className="saqr-camera-viewfinder" data-camera-viewfinder="">
            <video ref={videoRef} aria-label="Live camera viewfinder" autoPlay muted playsInline className="absolute inset-0 h-full w-full object-contain" />
            {cameraState.phase === "live" ? <><ScanGuide />{liveMode && previewEnabled && !editingLocked && !capturing && remaining > 0 && <LiveScanPreview key={files.length} videoRef={videoRef} onHeldChange={setPreviewReaction} onAdd={file => addFiles([file])} />}</> : (
              <div className="absolute inset-0 grid place-items-center p-5">
                <p role="status" className="rounded-control bg-camera p-3 text-center text-support">Opening camera…</p>
              </div>
            )}
          </div>
          {liveMode && cameraState.phase === "live" && <div className="saqr-camera-controls grid gap-1 py-2">
            <Button variant="text" disabled={editingLocked || remaining === 0} aria-pressed={previewEnabled} onClick={() => setPreviewEnabled(value => !value)} className="!text-primary-foreground">{previewEnabled ? "Stop live preview" : "Enable live VAT preview"}</Button>
            <p className="text-center text-label text-accent-soft">Optional: send periodic camera frames to the local OCR backend. Preliminary only.</p>
          </div>}
          <div className="saqr-camera-controls grid grid-cols-[1fr_auto_1fr] items-center gap-2 py-4">
            <Button variant="text" aria-label="Choose files" disabled={editingLocked || remaining === 0} onClick={() => regularPicker.current?.click()} className="!px-2 !text-primary-foreground">Files</Button>
            <IconButton variant="text" aria-label="Take photo" disabled={editingLocked || cameraState.phase !== "live" || previewHeld || capturing || remaining === 0} onClick={() => void takePhoto()} className="size-[68px] border-[3px] border-primary-foreground !text-primary-foreground">
              <span aria-hidden="true" className="size-14 rounded-pill bg-primary-foreground" />
            </IconButton>
            <Button variant="text" aria-label="Use native camera" disabled={editingLocked || remaining === 0} onClick={() => nativePicker.current?.click()} className="!px-2 !text-primary-foreground">Camera</Button>
          </div>
          <div className="saqr-camera-sheet grid min-w-0 gap-4 bg-background text-foreground">
            {previewReaction && <SaqrCallout autoPlay mood={previewReaction.status === "possible_mismatch" ? "suspicious" : "calm"} line={previewReaction.status === "possible_mismatch" ? (previewReaction.boxes[0]?.field === "total_vat_fils" ? "I spotted a possible VAT amount mismatch. Add this invoice to the batch for a full check." : "I spotted a possible total mismatch. Add this invoice to the batch for a full check.") : "I read the totals and found no arithmetic hint. Add this invoice for a full check."} />}
            {captures}
          </div>
        </div>
      )}
    </AppShell>
  );
}

export function BatchScanner() {
  const params = useParams<{ batchId?: string }>();
  const batchId = typeof params.batchId === "string" ? params.batchId : "";
  const query = useQuery(batchQuery(browserBatch, batchId));
  if (query.data) return <ScanSession key={query.data.id} batch={query.data} />;

  const missing = !batchId || (query.error instanceof ApiError && query.error.status === 404);
  return (
    <AppShell header={<><SkipLink label="Skip to main content" /><BackHeader href="/clients" backLabel="Back to clients" title="Saqr." eyebrow="Invoice batch" /></>} footer={missing ? <PrimaryCTALink href="/clients">Choose client</PrimaryCTALink> : undefined}>
      <section className="grid gap-4">
        <h1 className="text-page font-extrabold">Scan invoices</h1>
        {(query.isError || missing) ? (
          <Card role="alert" className="grid gap-3">
            <p className="text-row font-bold text-risk-high">{missing ? "This batch link is invalid or no longer available." : "Couldn’t load the batch."}</p>
            {!missing && <Button variant="secondary" disabled={query.isFetching} onClick={() => void query.refetch()}>Retry</Button>}
          </Card>
        ) : <Card role="status" className="grid gap-3"><p>Loading batch…</p><Skeleton className="h-32" /></Card>}
      </section>
    </AppShell>
  );
}
