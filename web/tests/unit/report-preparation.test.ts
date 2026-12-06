import { describe, expect, it } from "vitest";
import { ApiError } from "@/lib/api/http";
import { isDefinitivePreparationFailure, isReportMissing, isReportStale } from "@/lib/report-preparation";

describe("report preparation error semantics", () => {
  it("only accepts the precise report-missing response", () => {
    expect(isReportMissing(new ApiError("REPORT_NOT_FOUND", 404))).toBe(true);
    expect(isReportMissing(new ApiError("RESOURCE_NOT_FOUND", 404))).toBe(false);
    expect(isReportMissing(new ApiError("REPORT_NOT_FOUND", 500))).toBe(false);
  });
  it("recognizes only the current-version stale response", () => {
    expect(isReportStale(new ApiError("REPORT_STALE", 409))).toBe(true);
    expect(isReportStale(new ApiError("REPORT_STALE", 404))).toBe(false);
    expect(isReportStale(new ApiError("BATCH_NOT_COMPLETE", 409))).toBe(false);
  });
  it("distinguishes preflight and definitive rejection from ambiguous outcomes", () => {
    expect(isDefinitivePreparationFailure(new Error("preflight failed"), false)).toBe(true);
    expect(isDefinitivePreparationFailure(new ApiError("BATCH_NOT_COMPLETE", 409), true)).toBe(true);
    expect(isDefinitivePreparationFailure(new ApiError("REPORT_NOT_ELIGIBLE", 409), true)).toBe(true);
    for (const status of [400, 401, 403, 404, 422]) {
      expect(isDefinitivePreparationFailure(new ApiError("REJECTED", status), true)).toBe(true);
    }
    for (const status of [0, 408, 409, 425, 429, 500, 503]) {
      expect(isDefinitivePreparationFailure(new ApiError("UNKNOWN", status), true)).toBe(false);
    }
    expect(isDefinitivePreparationFailure(new Error("invalid response after write"), true)).toBe(false);
  });
});
