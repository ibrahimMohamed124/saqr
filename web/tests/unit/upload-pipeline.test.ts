import { describe, expect, it, vi } from "vitest";
import {
  fitImageSize,
  MAX_UPLOAD_FILE_BYTES,
  MAX_UPLOAD_REQUEST_FILE_BYTES,
  prepareUploadFile,
  submitUpload,
  UploadFailure,
} from "@/lib/upload-pipeline";
import { createMockApi } from "@/lib/api/mock";
import { ApiError } from "@/lib/api/http";

const pdf = () => new File(["%PDF-1.4\n%%EOF"], "invoice.pdf", { type: "application/pdf" });

function largePdf(sizeBytes: number, name: string) {
  const bytes = new Uint8Array(sizeBytes);
  bytes.set(new TextEncoder().encode("%PDF-1.4\n"));
  return new File([bytes], name, { type: "application/pdf" });
}

function uploadReceipt(batchId: string, id: string) {
  return { batch_id: batchId, accepted: 1, invoices: [{ id, status: "UPLOADED" as const }] };
}
async function setup() {
  const api = createMockApi(() => 0);
  const client = await api.createClient({ display_name: "Synthetic" });
  const { id } = await api.createBatch(client.id);
  return { api, id };
}
describe("upload pipeline", () => {
  it("preserves PDF bytes and dimensions without upscaling", async () => {
    const file = pdf();
    expect(await prepareUploadFile(file)).toBe(file);
    expect(fitImageSize(4800, 3200)).toEqual({ width: 2400, height: 1600 });
    expect(fitImageSize(600, 900)).toEqual({ width: 600, height: 900 });
    expect(fitImageSize(1200, 4800)).toEqual({ width: 600, height: 2400 });
    expect(() => fitImageSize(0, 100)).toThrow();
  });
  it("uploads one record per file and returns the confirmed receipt", async () => {
    const { api, id } = await setup();
    const phase = vi.fn();
    const receipt = await submitUpload(api, id, [pdf(), pdf()], phase);
    expect(receipt.accepted).toBe(2);
    expect(phase.mock.calls.map(call => call[0])).toEqual(["preparing", "uploading"]);
    expect((await api.getBatch(id)).progress.total).toBe(2);
  });
  it("fails before write when cumulative cap is exceeded", async () => {
    const { api, id } = await setup();
    await api.upload(id, Array.from({ length: 19 }, pdf));
    const upload = vi.spyOn(api, "upload");
    await expect(submitUpload(api, id, [pdf(), pdf()], vi.fn())).rejects.toMatchObject({ kind: "safe", message: expect.stringContaining("20") });
    expect(upload).not.toHaveBeenCalled();
  });
  it("splits two 11 MiB PDFs into sequential requests below the multipart budget", async () => {
    const { api, id } = await setup();
    const upload = vi.spyOn(api, "upload")
      .mockResolvedValueOnce(uploadReceipt(id, "first"))
      .mockResolvedValueOnce(uploadReceipt(id, "second"));
    const files = [
      largePdf(11 * 1024 * 1024, "first.pdf"),
      largePdf(11 * 1024 * 1024, "second.pdf"),
    ];

    const receipt = await submitUpload(api, id, files, vi.fn());

    expect(MAX_UPLOAD_REQUEST_FILE_BYTES).toBe(20 * 1024 * 1024);
    expect(MAX_UPLOAD_FILE_BYTES).toBe(20 * 1024 * 1024);
    expect(upload).toHaveBeenCalledTimes(2);
    expect(
      upload.mock.calls.map(call => call[1].reduce((sum, file) => sum + file.size, 0)),
    ).toEqual([11 * 1024 * 1024, 11 * 1024 * 1024]);
    expect(receipt).toMatchObject({ batch_id: id, accepted: 2 });
    expect(receipt.invoices.map(item => item.id)).toEqual(["first", "second"]);
  });
  it("keeps a single request when several PDFs fit the request budget", async () => {
    const { api, id } = await setup();
    const upload = vi.spyOn(api, "upload").mockResolvedValueOnce({
      batch_id: id,
      accepted: 2,
      invoices: [
        { id: "first", status: "UPLOADED" },
        { id: "second", status: "UPLOADED" },
      ],
    });
    const files = [
      largePdf(9 * 1024 * 1024, "first.pdf"),
      largePdf(9 * 1024 * 1024, "second.pdf"),
    ];

    const receipt = await submitUpload(api, id, files, vi.fn());

    expect(upload).toHaveBeenCalledTimes(1);
    expect(upload.mock.calls[0][1]).toHaveLength(2);
    expect(receipt.accepted).toBe(2);
  });
  it("rejects a file over the per-file limit before any write", async () => {
    const { api, id } = await setup();
    const upload = vi.spyOn(api, "upload");
    await expect(submitUpload(
      api, id, [largePdf(MAX_UPLOAD_FILE_BYTES + 1, "too-large.pdf")], vi.fn(),
    )).rejects.toMatchObject({ kind: "safe", acceptedFileCount: 0 });
    expect(upload).not.toHaveBeenCalled();
  });
  it("reports confirmed partial success for a later explicit API rejection", async () => {
    const { api, id } = await setup();
    const upload = vi.spyOn(api, "upload")
      .mockResolvedValueOnce(uploadReceipt(id, "first"))
      .mockRejectedValueOnce(new ApiError("BATCH_LIMIT_REACHED", 409));
    const files = [
      largePdf(11 * 1024 * 1024, "first.pdf"),
      largePdf(11 * 1024 * 1024, "second.pdf"),
    ];

    await expect(submitUpload(api, id, files, vi.fn())).rejects.toMatchObject({
      kind: "safe",
      acceptedFileCount: 1,
      message: expect.stringContaining("Uploaded 1 of 2 files"),
    });
    expect(upload).toHaveBeenCalledTimes(2);
  });
  it("shows a definitive 413 as a safe rejection instead of an uncertain upload", async () => {
    const { api, id } = await setup();
    const upload = vi.spyOn(api, "upload").mockRejectedValueOnce(new ApiError("UPLOAD_TOO_LARGE", 413));

    await expect(submitUpload(api, id, [pdf()], vi.fn())).rejects.toMatchObject({
      kind: "safe",
      acceptedFileCount: 0,
      message: expect.stringContaining("too large"),
    });
    expect(upload).toHaveBeenCalledTimes(1);
  });
  it("treats a request timeout as uncertain even when the server returned a client error", async () => {
    const { api, id } = await setup();
    const upload = vi.spyOn(api, "upload").mockRejectedValueOnce(new ApiError("REQUEST_TIMEOUT", 408));

    await expect(submitUpload(api, id, [pdf()], vi.fn())).rejects.toMatchObject({
      kind: "uncertain",
      acceptedFileCount: 0,
    });
    expect(upload).toHaveBeenCalledTimes(1);
  });
  it("treats duplicate invoice IDs across chunk receipts as an uncertain result", async () => {
    const { api, id } = await setup();
    const upload = vi.spyOn(api, "upload")
      .mockResolvedValueOnce(uploadReceipt(id, "same"))
      .mockResolvedValueOnce(uploadReceipt(id, "same"));
    const files = [
      largePdf(11 * 1024 * 1024, "first.pdf"),
      largePdf(11 * 1024 * 1024, "second.pdf"),
    ];

    await expect(submitUpload(api, id, files, vi.fn())).rejects.toMatchObject({
      kind: "uncertain",
      acceptedFileCount: 1,
    });
    expect(upload).toHaveBeenCalledTimes(2);
  });
  it("keeps partial network failures uncertain and never replays confirmed chunks", async () => {
    const { api, id } = await setup();
    const upload = vi.spyOn(api, "upload")
      .mockResolvedValueOnce(uploadReceipt(id, "first"))
      .mockRejectedValueOnce(new Error("connection lost"));
    const files = [
      largePdf(11 * 1024 * 1024, "first.pdf"),
      largePdf(11 * 1024 * 1024, "second.pdf"),
    ];

    await expect(submitUpload(api, id, files, vi.fn())).rejects.toMatchObject({
      kind: "uncertain",
      acceptedFileCount: 1,
    });
    expect(upload).toHaveBeenCalledTimes(2);
  });
  it("does not write after unsupported file preparation", async () => {
    const { api, id } = await setup();
    const upload = vi.spyOn(api, "upload");
    await expect(submitUpload(api, id, [new File(["x"], "bad.svg", { type: "image/svg+xml" })], vi.fn())).rejects.toMatchObject({ kind: "safe" });
    expect(upload).not.toHaveBeenCalled();
  });
  it("treats lost responses and partial receipts as uncertain without replay", async () => {
    const { api, id } = await setup();
    const upload = vi.spyOn(api, "upload").mockRejectedValueOnce(new Error("lost"));
    await expect(submitUpload(api, id, [pdf()], vi.fn())).rejects.toMatchObject({ kind: "uncertain" });
    expect(upload).toHaveBeenCalledTimes(1);
    upload.mockResolvedValueOnce({ batch_id: id, accepted: 1, invoices: [{ id: "one", status: "UPLOADED" }] });
    await expect(submitUpload(api, id, [pdf(), pdf()], vi.fn())).rejects.toBeInstanceOf(UploadFailure);
    expect(upload).toHaveBeenCalledTimes(2);
  });
  it("rejects a wrong batch or duplicate receipt IDs", async () => {
    const { api, id } = await setup();
    const upload = vi.spyOn(api, "upload");
    upload.mockResolvedValueOnce({ batch_id: "other", accepted: 1, invoices: [{ id: "one", status: "UPLOADED" }] });
    await expect(submitUpload(api, id, [pdf()], vi.fn())).rejects.toMatchObject({ kind: "uncertain" });
    upload.mockResolvedValueOnce({ batch_id: id, accepted: 2, invoices: [{ id: "one", status: "UPLOADED" }, { id: "one", status: "UPLOADED" }] });
    await expect(submitUpload(api, id, [pdf(), pdf()], vi.fn())).rejects.toMatchObject({ kind: "uncertain" });
  });
  it("honors cancellation before a write", async () => {
    const { api, id } = await setup();
    const controller = new AbortController();
    controller.abort();
    const upload = vi.spyOn(api, "upload");
    await expect(submitUpload(api, id, [pdf()], vi.fn(), controller.signal)).rejects.toMatchObject({ kind: "safe" });
    expect(upload).not.toHaveBeenCalled();
  });
});
