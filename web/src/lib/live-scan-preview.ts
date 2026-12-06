export type PreviewBox = { field: "total_vat_fils" | "grand_total_fils"; x: number; y: number; width: number; height: number };
export type PreviewResult = { status: "insufficient" | "no_hint" | "possible_mismatch"; boxes: PreviewBox[] };

/** Public build-time opt-in; backend environment guard remains authoritative. */
export function livePreviewEnabled(mode: string | undefined, flag: string | undefined): boolean {
  return (mode === undefined || mode === "live") && flag === "true";
}

export function decodePreview(value: unknown): PreviewResult {
  if (!value || typeof value !== "object") throw new Error("Invalid preview");
  const result = value as Record<string, unknown>;
  if (result.status !== "insufficient" && result.status !== "no_hint" && result.status !== "possible_mismatch") throw new Error("Invalid status");
  if (!Array.isArray(result.boxes) || result.boxes.length !== (result.status === "possible_mismatch" ? 1 : 0)) throw new Error("Invalid boxes");
  const boxes = result.boxes.map((item: unknown): PreviewBox => {
    if (!item || typeof item !== "object") throw new Error("Invalid box");
    const box = item as PreviewBox;
    if (box.field !== "total_vat_fils" && box.field !== "grand_total_fils") throw new Error("Invalid field");
    if (![box.x,box.y,box.width,box.height].every(n => typeof n === "number" && Number.isFinite(n))
      || box.x < 0 || box.y < 0 || box.width <= 0 || box.height <= 0 || box.x + box.width > 1.000001 || box.y + box.height > 1.000001) throw new Error("Invalid geometry");
    return {field:box.field,x:box.x,y:box.y,width:box.width,height:box.height};
  });
  return {status:result.status,boxes};
}

export function frameMoved(a: Uint8Array, b: Uint8Array): boolean {
  if (!a.length || a.length !== b.length) return true;
  let total = 0, changed = 0;
  for (let i=0;i<a.length;i++) {
    const delta = Math.abs(a[i] - b[i]);
    total += delta;
    if (delta > 18) changed++;
  }
  return total / a.length > 3 || changed / a.length > .025;
}

export function containRect(width: number,height: number,sourceWidth: number,sourceHeight: number) {
  if ([width,height,sourceWidth,sourceHeight].some(n => !Number.isFinite(n) || n<=0)) return null;
  const scale = Math.min(width/sourceWidth,height/sourceHeight);
  const w = sourceWidth*scale, h=sourceHeight*scale;
  return {left:(width-w)/2,top:(height-h)/2,width:w,height:h};
}

export async function requestPreview(frame: Blob, signal: AbortSignal): Promise<PreviewResult> {
  if (!livePreviewEnabled(process.env.NEXT_PUBLIC_API_MODE, process.env.NEXT_PUBLIC_LIVE_SCAN_PREVIEW_ENABLED)) throw new Error("Live preview disabled");
  const base = process.env.NEXT_PUBLIC_API_BASE_URL;
  if (!base) throw new Error("Live backend required");
  const url = new URL(base);
  if (!["http:","https:"].includes(url.protocol) || url.username || url.password || url.search || url.hash) throw new Error("Invalid API URL");
  const body = new FormData();
  body.append("frame",frame,"preview.jpg");
  const response = await fetch(url.toString().replace(/\/$/,"")+"/scan-preview",{method:"POST",body,signal,cache:"no-store",credentials:"omit",redirect:"error"});
  if (!response.ok) throw new Error("HTTP " + response.status);
  return decodePreview(await response.json());
}
