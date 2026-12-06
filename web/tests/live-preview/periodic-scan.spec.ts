import { expect, test } from "@playwright/test";
import { installCameraFixture, waitForLiveCamera } from "../e2e/support/camera-fixture";

test("opt-in sends JPEG frames and retries even with scene movement", async ({ page }) => {
  await installCameraFixture(page, "live");
  // Simulate large per-frame pixel changes in the synthetic camera source.
  await page.addInitScript(() => {
    const original = CanvasRenderingContext2D.prototype.fillRect;
    let count = 0;
    CanvasRenderingContext2D.prototype.fillRect = function (x, y, w, h) {
      if (this.canvas.width === 640 && this.canvas.height === 480 && x === 0 && y === 0 && w === 640 && h === 480) {
        this.fillStyle = count++ % 2 ? "#333" : "#eee";
      }
      return original.call(this, x, y, w, h);
    };
  });
  let requests = 0;
  await page.route("**/test-api/v1/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/scan-preview")) {
      expect(route.request().method()).toBe("POST");
      expect(route.request().headers()["content-type"]).toContain("multipart/form-data");
      requests++;
      await route.fulfill({ status: requests === 1 ? 503 : 200, json: { status: "insufficient", boxes: [] } });
    } else if (path.endsWith("/batches/test-batch")) {
      await route.fulfill({ json: { id: "test-batch", client_id: "test-client", status: "CREATED", currency: "AED", progress: { total: 0, ready: 0, manual_review: 0, failed: 0 }, vat_at_risk_fils: 0, invoices: [] } });
    } else {
      await route.fulfill({ status: 404, json: {} });
    }
  });
  await page.goto("/batches/test-batch/scan");
  await waitForLiveCamera(page);
  expect(requests).toBe(0);
  await page.getByRole("button", { name: "Enable live VAT preview" }).click();
  await expect.poll(() => requests, { timeout: 15000 }).toBeGreaterThanOrEqual(2);
  await page.getByRole("button", { name: "Scan diagnostics" }).click();
  await expect(page.locator("[data-scan-diagnostics]")).toContainText(/Responses: [1-9]/);
  await expect(page.locator("[data-live-preview-box]")).toHaveCount(0);
  await page.getByRole("button", { name: "Stop live preview" }).click();
  const stopped = requests;
  await page.waitForTimeout(2400);
  expect(requests).toBe(stopped);
});


test("a delayed mismatch holds the exact submitted image and resumes explicitly", async ({ page }) => {
  await installCameraFixture(page, "live");
  let requests = 0;
  await page.route("**/test-api/v1/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/scan-preview")) {
      requests++;
      await new Promise(resolve => setTimeout(resolve, 500));
      await route.fulfill({ json: { status: "possible_mismatch", boxes: [{ field: "total_vat_fils", x: .65, y: .5, width: .2, height: .1 }] } });
    } else if (path.endsWith("/batches/test-batch")) {
      await route.fulfill({ json: { id: "test-batch", client_id: "test-client", status: "CREATED", currency: "AED", progress: { total: 0, ready: 0, manual_review: 0, failed: 0 }, vat_at_risk_fils: 0, invoices: [] } });
    } else {
      await route.fulfill({ status: 404, json: {} });
    }
  });
  await page.goto("/batches/test-batch/scan");
  const shutter = await waitForLiveCamera(page);
  await page.getByRole("button", { name: "Enable live VAT preview" }).click();
  const held = page.locator("[data-held-preview]");
  await expect(held).toBeVisible({ timeout: 15000 });
  await expect(held.getByRole("img", { name: "Scanned invoice frame" })).toHaveCSS("background-image", /blob:/);
  await expect(held.locator("[data-live-preview-box=total_vat_fils]")).toBeVisible();
  await expect(shutter).toBeDisabled();
  await page.waitForTimeout(2400);
  expect(requests).toBe(1);
  await page.getByRole("button", { name: "Resume live scan" }).click();
  await expect.poll(() => requests).toBeGreaterThanOrEqual(2);
  await page.getByRole("button", { name: "Stop live preview" }).click();
  await expect(held).toHaveCount(0);
  await expect(shutter).toBeEnabled();
});


test("confirmed scan stages one invoice and uses the ordinary batch upload", async ({ page }) => {
  await installCameraFixture(page, "live");
  await page.addInitScript(() => {
    Object.defineProperty(window, "SpeechSynthesisUtterance", { configurable: true, value: class {
      constructor(public text: string) {}
    } });
    Object.defineProperty(window, "speechSynthesis", { configurable: true, value: {
      getVoices: () => [{ lang: "en-US", localService: true, default: true }],
      speak: (utterance: { text: string; onstart?: () => void; onend?: () => void }) => {
        document.documentElement.dataset.scanSpoken = utterance.text;
        utterance.onstart?.(); utterance.onend?.();
      },
      cancel: () => {},
    } });
  });
  let uploads = 0;
  await page.route("**/test-api/v1/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/scan-preview")) {
      await route.fulfill({ json: { status: "no_hint", boxes: [] } });
    } else if (path.endsWith("/batches/test-batch/invoices")) {
      expect(route.request().method()).toBe("POST");
      expect(route.request().headers()["content-type"]).toContain("multipart/form-data");
      expect(route.request().postDataBuffer()?.toString("latin1")).toContain('name="files"; filename="scan-');
      uploads++;
      await route.fulfill({ json: { batch_id: "test-batch", accepted: 1, invoices: [{ id: "invoice-1", status: "UPLOADED" }] } });
    } else if (path.endsWith("/batches/test-batch")) {
      await route.fulfill({ json: {
        id: "test-batch", client_id: "test-client", status: uploads ? "PROCESSING" : "CREATED",
        currency: "AED", progress: { total: uploads ? 1 : 0, ready: 0, manual_review: 0, failed: 0 },
        vat_at_risk_fils: 0, invoices: uploads ? [{ id: "invoice-1", invoice_number: null, status: "UPLOADED", risk_level: null, input_vat_fils: null }] : [],
      } });
    } else {
      await route.fulfill({ status: 404, json: {} });
    }
  });
  await page.goto("/batches/test-batch/scan");
  await waitForLiveCamera(page);
  await page.getByRole("button", { name: "Enable live VAT preview" }).click();
  await expect(page.getByRole("heading", { name: "Saqr says" })).toBeVisible({ timeout: 15000 });
  await expect(page.getByText("I read the totals and found no arithmetic hint. Add this invoice for a full check.")).toBeVisible();
  await expect(page.locator("html")).toHaveAttribute("data-scan-spoken", "I read the totals and found no arithmetic hint. Add this invoice for a full check.");
  expect(uploads).toBe(0);
  await page.getByRole("button", { name: "Add to batch" }).click();
  await expect(page.getByText("1 captured", { exact: true })).toBeVisible();
  expect(uploads).toBe(0);
  await page.getByRole("button", { name: "Stop live preview" }).click();
  await page.getByRole("button", { name: "Start checking" }).click();
  await expect(page).toHaveURL(/\/batches\/test-batch$/);
  expect(uploads).toBe(1);
});
