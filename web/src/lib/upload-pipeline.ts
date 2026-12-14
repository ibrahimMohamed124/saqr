import {
  MAX_BATCH_INVOICES,
  MAX_UPLOAD_FILE_BYTES,
  MAX_UPLOAD_REQUEST_FILE_BYTES,
  type SaqrApi,
  type UploadReceipt,
} from "./api/contracts";
import { ApiError } from "./api/http";

export { MAX_UPLOAD_FILE_BYTES, MAX_UPLOAD_REQUEST_FILE_BYTES } from "./api/contracts";

export const MAX_IMAGE_EDGE = 2400;
// Keep the sum of file bytes below the server's fixed per-request file-byte budget;
// bounded multipart framing overhead is accounted for separately by the API.
const RASTER_TYPES = new Set(["image/jpeg", "image/png", "image/webp", "image/heic", "image/heif"]);
type UploadApi = Pick<SaqrApi, "getBatch" | "upload">;
export type UploadPhase = "preparing" | "uploading";

export class UploadFailure extends Error {
  constructor(
    public readonly kind: "safe" | "uncertain",
    message: string,
    public readonly acceptedFileCount = 0,
  ) {
    super(message);
    this.name = "UploadFailure";
  }
}

export function fitImageSize(width: number, height: number) {
  if (!Number.isFinite(width) || !Number.isFinite(height) || width < 1 || height < 1) {
    throw new Error("Invalid image dimensions");
  }
  const scale = Math.min(1, MAX_IMAGE_EDGE / Math.max(width, height));
  return { width: Math.max(1, Math.round(width * scale)), height: Math.max(1, Math.round(height * scale)) };
}

async function decodeImage(file: File): Promise<{ source: CanvasImageSource; width: number; height: number; close: () => void }> {
  if (typeof createImageBitmap === "function") {
    try {
      const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
      return { source: bitmap, width: bitmap.width, height: bitmap.height, close: () => bitmap.close() };
    } catch {
      // Some device formats are decodable only through the browser image element.
    }
  }
  const url = URL.createObjectURL(file);
  try {
    const image = new Image();
    image.src = url;
    await image.decode();
    return { source: image, width: image.naturalWidth, height: image.naturalHeight, close: () => URL.revokeObjectURL(url) };
  } catch (error) {
    URL.revokeObjectURL(url);
    throw error;
  }
}

export async function prepareUploadFile(file: File): Promise<File> {
  if (file.size === 0) throw new UploadFailure("safe", "Remove empty files before checking.");
  if (file.type === "application/pdf") return file;
  if (!RASTER_TYPES.has(file.type.toLowerCase())) {
    throw new UploadFailure("safe", "Choose a JPEG, PNG, WebP, compatible HEIC image or PDF.");
  }
  let decoded: Awaited<ReturnType<typeof decodeImage>> | undefined;
  let canvas: HTMLCanvasElement | undefined;
  try {
    decoded = await decodeImage(file);
    const size = fitImageSize(decoded.width, decoded.height);
    canvas = document.createElement("canvas");
    canvas.width = size.width;
    canvas.height = size.height;
    const context = canvas.getContext("2d");
    if (!context) throw new Error("Canvas unavailable");
    const type = file.type === "image/png" ? "image/png" : "image/jpeg";
    if (type === "image/jpeg") {
      context.fillStyle = "#ffffff";
      context.fillRect(0, 0, size.width, size.height);
    }
    context.imageSmoothingEnabled = true;
    context.imageSmoothingQuality = "high";
    context.drawImage(decoded.source, 0, 0, size.width, size.height);
    const target = canvas;
    const blob = await new Promise<Blob>((resolve, reject) => {
      target.toBlob(value => value ? resolve(value) : reject(new Error("Image encoding failed")), type, 0.92);
    });
    if (blob.type !== type || blob.size === 0) throw new Error("Unexpected image encoding");
    const base = file.name.replace(/\.[^.]+$/, "") || "invoice";
    return new File([blob], base + (type === "image/png" ? ".png" : ".jpg"), { type, lastModified: file.lastModified });
  } catch {
    throw new UploadFailure("safe", "An image couldn’t be read. Remove it or choose another image.");
  } finally {
    decoded?.close();
    if (canvas) { canvas.width = 0; canvas.height = 0; }
  }
}

function confirmReceipt(receipt: UploadReceipt, batchId: string, count: number) {
  const ids = receipt.invoices.map(invoice => invoice.id);
  if (receipt.batch_id !== batchId || receipt.accepted !== count || ids.length !== count ||
      ids.some(id => !id.trim()) || new Set(ids).size !== count) {
    throw new Error("Unconfirmed upload receipt");
  }
}

function splitUploadRequests(files: readonly File[]): File[][] {
  const groups: File[][] = [];
  let current: File[] = [];
  let currentBytes = 0;
  for (const file of files) {
    if (file.size > MAX_UPLOAD_FILE_BYTES) {
      throw new UploadFailure("safe", `Each file must be ${MAX_UPLOAD_FILE_BYTES / (1024 * 1024)} MiB or smaller.`);
    }
    if (current.length && currentBytes + file.size > MAX_UPLOAD_REQUEST_FILE_BYTES) {
      groups.push(current);
      current = [];
      currentBytes = 0;
    }
    current.push(file);
    currentBytes += file.size;
  }
  if (current.length) groups.push(current);
  return groups;
}

function isDefinitiveUploadRejection(error: unknown): boolean {
  // An explicit client error means this request was rejected before persistence.
  // Timeouts and server errors can happen after a write and must remain uncertain.
  return error instanceof ApiError && error.status >= 400 && error.status < 500 && error.status !== 408;
}

function partialUploadMessage(accepted: number, total: number): string {
  return `Uploaded ${accepted} of ${total} files. The remaining files were not accepted. Review the batch, then retry the remaining files.`;
}

export async function submitUpload(
  api: UploadApi,
  batchId: string,
  files: readonly File[],
  onPhase: (phase: UploadPhase) => void,
  signal?: AbortSignal,
): Promise<UploadReceipt> {
  let acceptedFiles: UploadReceipt["invoices"] = [];
  let requestInFlight = false;
  try {
    signal?.throwIfAborted();
    if (!files.length || files.length > MAX_BATCH_INVOICES) {
      throw new UploadFailure("safe", `Choose between 1 and ${MAX_BATCH_INVOICES} invoice files.`);
    }
    onPhase("preparing");
    const prepared: File[] = [];
    for (const file of files) {
      signal?.throwIfAborted();
      prepared.push(await prepareUploadFile(file));
    }
    const requests = splitUploadRequests(prepared);
    signal?.throwIfAborted();

    // Re-read immediately before the first write; the server remains authoritative for
    // the atomic cap because another client may upload concurrently.
    const batch = await api.getBatch(batchId, signal);
    if (batch.id !== batchId || batch.progress.total !== batch.invoices.length) {
      throw new UploadFailure("safe", "Couldn’t verify the batch. Try again.");
    }
    if (batch.progress.total + prepared.length > MAX_BATCH_INVOICES) {
      throw new UploadFailure("safe", `You can add up to ${MAX_BATCH_INVOICES} invoices per batch.`);
    }

    onPhase("uploading");
    for (const requestFiles of requests) {
      signal?.throwIfAborted();
      requestInFlight = true;
      const receipt = await api.upload(batchId, requestFiles, signal);
      confirmReceipt(receipt, batchId, requestFiles.length);
      const existingIds = new Set(acceptedFiles.map(invoice => invoice.id));
      if (receipt.invoices.some(invoice => existingIds.has(invoice.id))) {
        throw new Error("Duplicate invoice ID across upload receipts");
      }
      acceptedFiles = [...acceptedFiles, ...receipt.invoices];
      requestInFlight = false;
    }

    return { batch_id: batchId, accepted: acceptedFiles.length, invoices: acceptedFiles };
  } catch (error) {
    const acceptedCount = acceptedFiles.length;
    if (requestInFlight && !isDefinitiveUploadRejection(error)) {
      throw new UploadFailure(
        "uncertain",
        "Couldn’t confirm the latest upload. View the batch before retrying to avoid duplicates.",
        acceptedCount,
      );
    }
    if (acceptedCount > 0) {
      throw new UploadFailure("safe", partialUploadMessage(acceptedCount, files.length), acceptedCount);
    }
    if (error instanceof UploadFailure) throw error;
    if (isDefinitiveUploadRejection(error)) {
      const status = (error as ApiError).status;
      const message = status === 413
        ? "The server rejected the upload because the request or a file is too large. Choose a smaller file."
        : "The server rejected the upload. Check the selected files and try again.";
      throw new UploadFailure("safe", message);
    }
    throw new UploadFailure("safe", "Couldn’t prepare the batch. Try again.");
  }
}
