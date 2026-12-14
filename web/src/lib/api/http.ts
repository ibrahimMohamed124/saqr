import {
  MAX_INVOICE_PAGE_BYTES,
  MAX_UPLOAD_PAGES,
  pageMimeTypes,
  type SaqrApi,
} from "./contracts";
import { decodeBatch, decodeClient, decodeClientList, decodeId, decodeInvoice, decodeReport, decodeReportEvent, decodeUpload, ContractError } from "./decode";

export class ApiError extends Error {
  constructor(public readonly code: string, public readonly status: number, public readonly requestId?: string) {
    super("Saqr API request failed (" + code + ")"); this.name = "ApiError";
  }
}
function errorFrom(status: number, value: unknown): ApiError {
  if (value && typeof value === "object" && "error" in value) {
    const e = value.error;
    if (e && typeof e === "object" && "code" in e && typeof e.code === "string") {
      return new ApiError(e.code, status, "request_id" in e && typeof e.request_id === "string" ? e.request_id : undefined);
    }
  }
  return new ApiError("HTTP_ERROR", status);
}
export function createHttpApi(baseUrl: string, fetcher: typeof fetch = fetch): SaqrApi {
  const base = new URL(baseUrl);
  if (!["http:", "https:"].includes(base.protocol) || base.username || base.password || base.search || base.hash) throw new Error("Invalid API base URL");
  const root = base.toString().replace(/\/$/, "");
  const request = async <T>(path: string, decode: (v: unknown) => T, init: RequestInit = {}): Promise<T> => {
    let res: Response;
    try { res = await fetcher(root + path, { ...init, cache: "no-store", credentials: "omit" }); }
    catch (e) { if (init.signal?.aborted) throw e; throw new ApiError("NETWORK_ERROR", 0); }
    let data: unknown;
    try { data = await res.json(); } catch { if (!res.ok) throw new ApiError("HTTP_ERROR", res.status); if (res.status !== 204) throw new ContractError("JSON"); }
    if (!res.ok) throw errorFrom(res.status, data);
    return decode(data);
  };
  const post = (body: unknown, signal?: AbortSignal): RequestInit => ({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal });
  const batch = (id: string) => "/batches/" + encodeURIComponent(id);
  return {
    listClients: (signal) => request("/clients", decodeClientList, { signal }),
    createClient: (input, signal) => request("/clients", decodeClient, post(input, signal)),
    createBatch: (clientId, signal) => request("/batches", decodeId, post({ client_id: clientId }, signal)),
    loadDemo: (id, signal) => request(batch(id) + "/demo", () => undefined, post({}, signal)),
    upload: (id, files, signal) => { const data = new FormData(); for (const file of files) data.append("files", file); return request(batch(id) + "/invoices", decodeUpload, { method: "POST", body: data, signal }); },
    getBatch: (id, signal) => request(batch(id), decodeBatch, { signal }),
    retryInvoice: (id, signal) => request("/invoices/" + encodeURIComponent(id) + "/retry", () => undefined, post({}, signal)),
    async getInvoicePage(id, index, signal) {
      if (!id.trim() || !Number.isInteger(index) || index < 0 || index >= MAX_UPLOAD_PAGES) throw new ContractError("page identity");
      let res: Response;
      try {
        res = await fetcher(root + "/invoices/" + encodeURIComponent(id) + "/pages/" + index, {
          signal, cache: "no-store", credentials: "omit", redirect: "error",
        });
      } catch (error) {
        if (signal?.aborted) throw error;
        throw new ApiError("NETWORK_ERROR", 0);
      }
      if (!res.ok) { await res.body?.cancel(); throw new ApiError("PAGE_UNAVAILABLE", res.status); }
      const type = res.headers.get("content-type")?.split(";")[0].trim().toLowerCase() ?? "";
      const cap = MAX_INVOICE_PAGE_BYTES;
      if (!pageMimeTypes.some(mime => mime === type) || Number(res.headers.get("content-length")) > cap || !res.body) {
        await res.body?.cancel();
        throw new ContractError("page content");
      }
      const reader = res.body.getReader();
      const chunks: ArrayBuffer[] = [];
      let length = 0;
      try {
        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          length += value.byteLength;
          if (length > cap) throw new ContractError("page size");
          const copy = new Uint8Array(value.byteLength);
          copy.set(value);
          chunks.push(copy.buffer);
        }
      } finally {
        await reader.cancel().catch(() => undefined);
        reader.releaseLock();
      }
      if (!length) throw new ContractError("empty page");
      return new Blob(chunks, { type });
    },
    getInvoice: (id, signal) => request("/invoices/" + encodeURIComponent(id), decodeInvoice, { signal }),
    getReport: (id, locale, signal) => request(batch(id) + "/report?language=" + encodeURIComponent(locale), decodeReport, { signal }),
    generateReport: (id, locale, signal) => request(batch(id) + "/report/generate", decodeReport, post({ language: locale }, signal)),
    async recordReportEvent(id, type, key, signal) {
      if (!id.trim() || !key.trim()) throw new ContractError("report event identity");
      const event = await request("/reports/" + encodeURIComponent(id) + "/events", decodeReportEvent, {
        ...post({ event_type: type }, signal),
        headers: { "Content-Type": "application/json", "Idempotency-Key": key },
      });
      if (event.report_id !== id || event.event_type !== type) throw new ContractError("report event scope");
      return event;
    },
  };
}
