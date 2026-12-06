"use client";

import { useEffect, useRef, useState, type RefObject } from "react";
import { containRect, requestPreview, type PreviewResult } from "@/lib/live-scan-preview";

const SAMPLE_MS = 250;
const REQUEST_INTERVAL = 2000;
type Phase = "waiting" | "checking" | "unavailable" | PreviewResult["status"];
type Diagnostics = { ready: number; dimensions: string; samples: number; attempts: number; responses: number; stage: string };

export function LiveScanPreview({ videoRef, onHeldChange, onAdd }: {
  videoRef: RefObject<HTMLVideoElement | null>;
  onHeldChange: (result: PreviewResult | null) => void;
  onAdd: (file: File) => boolean;
}) {
  const [phase, setPhase] = useState<Phase>("waiting");
  const [result, setResult] = useState<PreviewResult | null>(null);
  const [rect, setRect] = useState<ReturnType<typeof containRect>>(null);
  const [diagnostics, setDiagnostics] = useState<Diagnostics>({ ready: 0, dimensions: "0×0", samples: 0, attempts: 0, responses: 0, stage: "Starting" });
  const [showDiagnostics, setShowDiagnostics] = useState(false);
  const [held, setHeld] = useState<{ url: string; width: number; height: number; blob: Blob } | null>(null);
  const [session, setSession] = useState(0);
  const confirmedFrame = useRef<Blob | null>(null);

  useEffect(() => {
    let active = true;
    let inflight: AbortController | null = null;
    let lastRequest = -Infinity;
    let epoch = 0;
    let sourceSize = "";
    let heldUrl: string | null = null;
    let heldSize: { width: number; height: number } | null = null;
    let observed: HTMLVideoElement | null = null;
    const frame = document.createElement("canvas");
    const stats: Diagnostics = { ready: 0, dimensions: "0×0", samples: 0, attempts: 0, responses: 0, stage: "Starting" };
    function publish(stage?: string) {
      if (stage) stats.stage = stage;
      if (active) setDiagnostics({ ...stats });
    }
    function clearOverlay() {
      if (heldUrl) URL.revokeObjectURL(heldUrl);
      heldUrl = null;
      heldSize = null;
      setHeld(null);
      onHeldChange(null);
      setResult(null);
    }
    function invalidate() {
      epoch++;
      inflight?.abort();
      clearOverlay();
      setPhase("waiting");
    }
    function layout() {
      const video = videoRef.current;
      setRect(video ? containRect(video.clientWidth, video.clientHeight, heldSize?.width ?? video.videoWidth, heldSize?.height ?? video.videoHeight) : null);
    }
    const observer = new ResizeObserver(layout);

    async function inspect(video: HTMLVideoElement, generation: number) {
      const controller = new AbortController();
      inflight = controller;
      setPhase("checking");
      const deadline = setTimeout(() => controller.abort(), 8000);
      let stage = "Capture";
      publish(stage);
      try {
        const scale = Math.min(1, 1600 / Math.max(video.videoWidth, video.videoHeight), Math.sqrt(1_900_000 / (video.videoWidth * video.videoHeight)));
        frame.width = Math.max(1, Math.floor(video.videoWidth * scale));
        frame.height = Math.max(1, Math.floor(video.videoHeight * scale));
        const context = frame.getContext("2d");
        if (!context) throw new Error("Canvas");
        context.drawImage(video, 0, 0, frame.width, frame.height);
        stage = "JPEG encoding";
        publish(stage);
        const blob = await new Promise<Blob>((resolve, reject) => frame.toBlob(value => value ? resolve(value) : reject(new Error("JPEG")), "image/jpeg", .9));
        if (!active || generation !== epoch) return;
        if (controller.signal.aborted || blob.size > 1_500_000) throw new Error("Frame unavailable");
        stage = "Request";
        stats.attempts++;
        publish(stage);
        const next = await requestPreview(blob, controller.signal);
        if (!active || generation !== epoch) return;
        stats.responses++;
        if (document.hidden || video !== videoRef.current) return;
        // Draw only on the identical JPEG submitted to OCR, never on a later live frame.
        if (next.status !== "insufficient") {
          heldUrl = URL.createObjectURL(blob);
          heldSize = { width: frame.width, height: frame.height };
          setHeld({ url: heldUrl, ...heldSize, blob });
          onHeldChange(next);
          layout();
        }
        setResult(next);
        setPhase(next.status);
        publish(next.status);
      } catch (error) {
        if (active && generation === epoch) {
          clearOverlay();
          setPhase("unavailable");
          const httpStatus = error instanceof Error && /^HTTP [1-5][0-9]{2}$/.test(error.message) ? error.message : null;
          publish(controller.signal.aborted ? "Request timed out" : httpStatus ?? stage + " failed");
        }
      } finally {
        clearTimeout(deadline);
        if (inflight === controller) inflight = null;
      }
    }
    function tick() {
      if (!active || document.hidden || heldUrl) return;
      const video = videoRef.current;
      stats.ready = video?.readyState ?? 0;
      stats.dimensions = (video?.videoWidth ?? 0) + "×" + (video?.videoHeight ?? 0);
      if (video !== observed) {
        observer.disconnect();
        observed = video;
        if (video) observer.observe(video);
        invalidate();
        sourceSize = "";
        layout();
      }
      if (!video || video.readyState < 2 || !video.videoWidth || !video.videoHeight) {
        if (sourceSize) { invalidate(); sourceSize = ""; }
        publish("Waiting for decoded video");
        return;
      }
      try {
        const dimensions = video.videoWidth + ":" + video.videoHeight;
        if (sourceSize !== dimensions) { invalidate(); sourceSize = dimensions; layout(); }
        stats.samples++;
        const now = performance.now();
        if (!inflight && now - lastRequest >= REQUEST_INTERVAL) {
          lastRequest = now;
          void inspect(video, epoch);
        } else {
          publish();
        }
      } catch {
        clearOverlay();
        setPhase("unavailable");
        publish("Video sampling failed");
      }
    }
    function hidden() {
      if (document.hidden) { invalidate(); publish("Paused"); }
      else tick();
    }
    document.addEventListener("visibilitychange", hidden);
    const interval = setInterval(tick, SAMPLE_MS);
    tick();
    return () => {
      active = false; epoch++; inflight?.abort(); clearInterval(interval); observer.disconnect();
      if (heldUrl) URL.revokeObjectURL(heldUrl);
      onHeldChange(null);
      document.removeEventListener("visibilitychange", hidden);
    };
  }, [videoRef, onHeldChange, session]);

  const message = phase === "possible_mismatch"
    ? result?.boxes[0]?.field === "total_vat_fils" ? "Possible VAT amount mismatch" : "Possible total mismatch"
    : phase === "checking" ? "Scanning invoice…" : phase === "no_hint" ? "No arithmetic hint — full check still needed"
    : phase === "insufficient" ? "Couldn’t read all totals — retrying" : phase === "unavailable" ? "Live preview unavailable — retrying"
    : "Waiting for camera frame…";
  function resume() {
    setHeld(null); setResult(null); setPhase("waiting");
    onHeldChange(null); setSession(value => value + 1);
  }
  function add() {
    if (!held || confirmedFrame.current === held.blob) return;
    confirmedFrame.current = held.blob;
    const file = new File([held.blob], "scan-" + Date.now() + ".jpg", { type: "image/jpeg" });
    if (onAdd(file)) resume();
    else confirmedFrame.current = null;
  }
  return <>
    {rect && phase === "checking" && <div aria-hidden="true" className="pointer-events-none absolute z-10 overflow-hidden" style={rect}>
      <span className="absolute inset-x-0 top-1/2 h-0.5 bg-emerald-400 motion-safe:animate-pulse" />
    </div>}
    {held && <div className="absolute inset-0 z-10 bg-camera" data-held-preview="">
      {rect && <div role="img" aria-label="Scanned invoice frame" className="absolute bg-contain bg-center bg-no-repeat" style={{ ...rect, backgroundImage: "url(" + held.url + ")" }}>
      {result?.boxes.map(box => <span key={box.field} data-live-preview-box={box.field} className="absolute rounded-sm border-2 border-dashed border-amber-400 bg-amber-400/15" style={{ left: box.x*100+"%", top: box.y*100+"%", width: box.width*100+"%", height: box.height*100+"%" }} />)}
      </div>}
    </div>}
    <div className="pointer-events-none absolute inset-x-3 bottom-3 z-20 grid justify-items-center gap-1">
      <p role="status" className="max-w-full rounded-control bg-camera/95 px-3 py-2 text-center text-support font-semibold text-primary-foreground">{message}</p>
      {held && <p className="rounded-control bg-camera/95 px-2 py-1 text-center text-label text-primary-foreground">Scanned frame · preliminary only</p>}
      {held && <div className="pointer-events-auto flex flex-wrap justify-center gap-2">
        <button type="button" className="rounded-control bg-primary-foreground px-3 py-2 text-support font-bold text-foreground" onClick={add}>Add to batch</button>
        <button type="button" className="rounded-control bg-camera px-3 py-2 text-support font-semibold text-primary-foreground" onClick={resume}>Resume live scan</button>
      </div>}
      {process.env.NODE_ENV === "development" && <>
        <button type="button" className="pointer-events-auto rounded-control bg-camera/95 px-3 py-2 text-label text-primary-foreground" aria-expanded={showDiagnostics} onClick={() => setShowDiagnostics(value => !value)}>Scan diagnostics</button>
        {showDiagnostics && <div data-scan-diagnostics="" className="rounded-control bg-camera/95 px-3 py-2 text-label text-primary-foreground">
          <p>Video: {diagnostics.ready} · {diagnostics.dimensions}</p>
          <p>Samples: {diagnostics.samples} · Requests: {diagnostics.attempts} · Responses: {diagnostics.responses}</p>
          <p>Stage: {diagnostics.stage}</p>
        </div>}
      </>}
    </div>
  </>;
}
