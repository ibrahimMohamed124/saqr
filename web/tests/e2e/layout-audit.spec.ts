import { expect, test } from "@playwright/test";
import { AUDIT_WIDTHS, auditLayout } from "./support/layout-audit";
import { installCameraFixture, openScanner, waitForLiveCamera } from "./support/camera-fixture";

// Every product route must be added here in the PR that creates it (docs/25-visual-language.md §9).
const ROUTES = ["/", "/dev/components", "/clients", "/clients/new"];

for (const route of ROUTES) {
  for (const width of AUDIT_WIDTHS) {
    test(`layout audit ${route} at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 844 });
      await page.emulateMedia({ reducedMotion: "reduce" });
      await page.goto(route);
      await page.evaluate(async () => { await document.fonts.ready; });
      if (route === "/clients") await expect(page.getByRole("radio").first()).toBeVisible();
      expect(await auditLayout(page)).toEqual([]);
    });
  }
}

// Dynamic batch route: create the fixture via the product action in the same browser session.
for (const width of AUDIT_WIDTHS) {
  test(`layout audit demo batch at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.goto("/");
    await page.getByRole("button", { name: "Try demo batch" }).click();
    await expect(page).toHaveURL(/\/batches\/[^/]+/);
    await expect(page.getByText("8/8", { exact: true })).toBeVisible({ timeout: 15000 });
    await expect(page.getByRole("heading", { name: "Batch results" })).toBeVisible();
    await page.evaluate(async () => { await document.fonts.ready; });
    expect(await auditLayout(page)).toEqual([]);
    await page.getByRole("button", { name: "Failed (1)", exact: true }).click();
    await expect(page.getByRole("button", { name: "Retry DEMO-007" })).toBeVisible();
    expect(await auditLayout(page)).toEqual([]);
  });
}

for (const width of AUDIT_WIDTHS) {
  for (const mode of ["live", "denied"] as const) {
    test(`layout audit scanner ${mode} at ${width}px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 844 });
      await page.emulateMedia({ reducedMotion: "reduce" });
      if (mode === "live") test.setTimeout(45000);
      await installCameraFixture(page, mode);
      await openScanner(page);
      if (mode === "live") await waitForLiveCamera(page);
      else await expect(page.getByRole("heading", { name: "Camera blocked" })).toBeVisible();
      await page.getByLabel("Choose photos or PDFs", { exact: true }).setInputFiles({ name: "example.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4\n%%EOF") });
      await expect(page.getByRole("button", { name: "Start checking" })).toBeEnabled();
      await page.evaluate(async () => { await document.fonts.ready; });
      expect(await auditLayout(page)).toEqual([]);
    });
  }
}


for (const width of AUDIT_WIDTHS) {
  test(`layout audit invoice detail at ${width}px`, async ({ page }) => {
    test.setTimeout(60000);
    await page.setViewportSize({ width, height: 844 });
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.goto("/");
    await page.getByRole("button", { name: "Try demo batch" }).click();
    await expect(page.getByRole("heading", { name: "Batch results" })).toBeVisible({ timeout: 15000 });
    await page.getByRole("link", { name: "Open DEMO-003" }).click();
    await expect(page.getByRole("heading", { name: "Invoice detail" })).toBeVisible();
    await expect(page.getByText("Page 1 of 2", { exact: true })).toBeVisible();
    // Wait for the first raster to finish decoding before replacing its blob URL.
    // A visible img alone is insufficient: it can still be opacity-0 during decode.
    const firstPage = page.getByRole("img", { name: "Invoice page 1", exact: true });
    await expect(firstPage).toHaveCSS("opacity", "1", { timeout: 15000 });
    await page.getByRole("button", { name: "Locate finding 1" }).click();
    await expect(page.getByText("Page 2 of 2", { exact: true })).toBeVisible();
    const secondPage = page.getByRole("img", { name: "Invoice page 2", exact: true });
    await expect(secondPage).toHaveCSS("opacity", "1", { timeout: 15000 });
    const overlay = page.locator("[data-canonical-page='1']:visible [data-field-overlay]");
    await expect(overlay).toHaveCount(1);
    await expect(overlay).toBeVisible();
    await expect(overlay).toHaveClass(/\bring-2\b/);
    await page.evaluate(async () => { await document.fonts.ready; });
    expect(await auditLayout(page)).toEqual([]);
  });
}

for (const width of AUDIT_WIDTHS) {
  test(`layout audit client report at ${width}px`, async ({ page }) => {
    test.setTimeout(60000);
    await page.setViewportSize({ width, height: 844 });
    await page.emulateMedia({ reducedMotion: "reduce" });
    await page.goto("/");
    await page.getByRole("button", { name: "Try demo batch" }).click();
    await expect(page.getByRole("heading", { name: "Batch results" })).toBeVisible({ timeout: 15000 });
    await page.getByRole("link", { name: "Report to client" }).click();
    await page.getByRole("button", { name: "Prepare report" }).click();
    await expect(page.getByRole("list", { name: "Supplier follow-ups" }).locator(":scope > li")).toHaveCount(0);
    await page.evaluate(async () => { await document.fonts.ready; });
    expect(await auditLayout(page)).toEqual([]);
    await page.getByRole("button", { name: "Preview report" }).click();
    await expect(page.getByRole("heading", { name: "Ready to share." })).toBeVisible();
    expect(await auditLayout(page)).toEqual([]);
    await page.getByRole("button", { name: "AR", exact: true }).click();
    await page.getByRole("button", { name: "إعداد التقرير" }).click();
    await expect(page.getByText(/مثال تجريبي فقط/)).toBeVisible();
    expect(await auditLayout(page)).toEqual([]);
  });
}
