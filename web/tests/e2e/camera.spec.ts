import { expect, test } from "@playwright/test";
import { installCameraFixture, openScanner, waitForLiveCamera } from "./support/camera-fixture";

test("captures real synthetic frames, removes drafts and releases tracks on exit", async ({ page }) => {
  test.setTimeout(45000);
  await installCameraFixture(page, "live");
  await openScanner(page);
  const shutter = await waitForLiveCamera(page);
  await shutter.click();
  await expect(page.getByText("1 captured", { exact: true })).toBeVisible();
  await shutter.click();
  await expect(page.getByText("2 captured", { exact: true })).toBeVisible();
  const previews = page.locator("[data-capture-preview]");
  await expect(previews).toHaveCount(2);
  await expect.poll(() => previews.first().evaluate(el => el instanceof HTMLImageElement && el.complete && el.naturalWidth === 640 && el.naturalHeight === 480)).toBe(true);
  await page.getByRole("button", { name: "Remove file 1" }).click();
  await page.getByRole("button", { name: "Remove file 1" }).click();
  await expect(page.getByText("0 captured", { exact: true })).toBeVisible();
  await page.getByRole("link", { name: "Back to clients" }).click();
  await expect(page).toHaveURL(/\/clients/);
  await expect(page.locator("html")).toHaveAttribute("data-camera-stopped", "true");
});

test("denied camera offers native and regular file selection without upload", async ({ page }) => {
  await installCameraFixture(page, "denied");
  await openScanner(page);
  await expect(page.getByRole("heading", { name: "Camera blocked" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Try again" })).toBeEnabled();
  const native = page.getByLabel("Native camera", { exact: true });
  await expect(native).toHaveAttribute("capture", "environment");
  await expect(native).toHaveAttribute("accept", "image/*");
  await page.getByLabel("Choose photos or PDFs", { exact: true }).setInputFiles({ name: "example.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4\n%%EOF") });
  await expect(page.getByText("example.pdf", { exact: true })).toBeVisible();
  await expect(page.getByText("1 captured", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Start checking" })).toBeEnabled();
  await page.getByLabel("Choose photos or PDFs", { exact: true }).setInputFiles(Array.from({ length: 20 }, (_, index) => ({ name: `example-${index}.pdf`, mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4\n%%EOF") })));
  await expect(page.getByText("You can add up to 20 invoices per batch.")).toBeVisible();
  await expect(page.getByText("1 captured", { exact: true })).toBeVisible();
  await expect(page.getByText(/mock mode|coming next/i)).toHaveCount(0);
});

test("unsupported camera retains file fallback and refresh does not create a new batch", async ({ page }) => {
  await installCameraFixture(page, "unsupported");
  await openScanner(page);
  await expect(page.getByRole("heading", { name: "Camera blocked" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Choose files" })).toBeEnabled();
  const url = page.url();
  await page.reload();
  await expect(page.getByText("This batch link is invalid or no longer available.")).toBeVisible();
  expect(page.url()).toBe(url);
});

test("late camera permission is released after leaving scanner", async ({ page }) => {
  await installCameraFixture(page, "late");
  await openScanner(page);
  await expect(page.locator("html")).toHaveAttribute("data-camera-requested", "true");
  await page.getByRole("link", { name: "Back to clients" }).click();
  await expect(page).toHaveURL(/\/clients/);
  await expect(page.locator("html")).toHaveAttribute("data-camera-stopped", "true");
});
