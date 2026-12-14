import { expect, test } from "@playwright/test";
import { installCameraFixture, openScanner, waitForLiveCamera } from "./support/camera-fixture";

test("demo second-page finding locates original VAT and missing TRN never invents a box", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Try demo batch" }).click();
  await expect(page.getByRole("heading", { name: "Batch results" })).toBeVisible({ timeout: 15000 });
  await page.getByRole("link", { name: "Open DEMO-003" }).click();
  await expect(page.getByRole("heading", { name: "Invoice detail" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "How Saqr checked", exact: true })).toHaveCount(0);
  await expect(page.getByText("Findings are flags for review, not tax advice.", { exact: true })).toHaveCount(0);
  await expect(page.getByText("Page 1 of 2", { exact: true })).toBeVisible();
  await expect(page.getByRole("img", { name: "Invoice page 1" })).toBeVisible();
  await expect(page.locator("[data-field-overlay]")).toHaveCount(0);
  await page.getByRole("button", { name: "Locate finding 1" }).click();
  await expect(page.getByText("Page 2 of 2", { exact: true })).toBeVisible();
  await expect(page.locator("[data-field-overlay]")).toHaveCount(1);
  await expect(page.getByText("Recorded VAT", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Previous page" }).click();
  await expect(page.locator("[data-field-overlay]")).toHaveCount(0);
  await page.getByRole("link", { name: "Back to batch" }).click();
  await expect(page.getByRole("heading", { name: "Batch results" })).toBeVisible();
  await page.getByRole("link", { name: "Open DEMO-002" }).click();
  await expect(page.getByRole("main").getByText("No confirmed location in the document.", { exact: true })).toBeVisible();
  await expect(page.locator("[data-field-overlay]")).toHaveCount(0);
});

test("uploaded PDF without canonical rendering remains review with no fake image", async ({ page }) => {
  await installCameraFixture(page, "denied");
  await openScanner(page);
  await expect(page.getByRole("heading", { name: "Camera blocked" })).toBeVisible();
  await page.getByLabel("Choose photos or PDFs", { exact: true }).setInputFiles({ name: "example.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4\n%%EOF") });
  await page.getByRole("button", { name: "Start checking" }).click();
  await expect(page.getByText("1/1", { exact: true })).toBeVisible({ timeout: 15000 });
  await page.getByRole("link", { name: "Open Invoice 1" }).click();
  await expect(page.getByRole("heading", { name: "Needs review" })).toBeVisible();
  await expect(page.getByText("Document preview is unavailable.", { exact: true })).toBeVisible();
  await expect(page.locator("[data-field-overlay]")).toHaveCount(0);
});


test("selected photo and live capture use the same canonical viewer without invented findings", async ({ page }) => {
  test.setTimeout(45000);
  await installCameraFixture(page, "live");
  await openScanner(page);
  const shutter = await waitForLiveCamera(page);
  await shutter.click();
  await expect(page.getByText("1 captured", { exact: true })).toBeVisible();
  const png = await page.evaluate(() => {
    const canvas = document.createElement("canvas");
    canvas.width = 300; canvas.height = 450;
    const ctx = canvas.getContext("2d")!;
    ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, 300, 450);
    ctx.fillStyle = "#123B3A"; ctx.fillRect(20, 20, 260, 40);
    return canvas.toDataURL("image/png").split(",")[1];
  });
  await page.getByLabel("Choose photos or PDFs", { exact: true }).setInputFiles({ name: "photo.png", mimeType: "image/png", buffer: Buffer.from(png, "base64") });
  await expect(page.getByText("2 captured", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Start checking" }).click();
  await expect(page.getByText("2/2", { exact: true })).toBeVisible({ timeout: 15000 });
  for (const [name, width, height] of [["Invoice 1", 640, 480], ["Invoice 2", 300, 450]] as const) {
    await page.getByRole("link", { name: "Open " + name, exact: true }).click();
    await expect(page.getByRole("heading", { name: "Needs review" })).toBeVisible();
    const image = page.getByRole("img", { name: "Invoice page 1" });
    await expect(image).toBeVisible();
    await expect.poll(() => image.evaluate(el => {
      const img = el as HTMLImageElement;
      return [img.naturalWidth, img.naturalHeight];
    })).toEqual([width, height]);
    await expect(page.locator("[data-field-overlay]")).toHaveCount(0);
    await page.getByRole("link", { name: "Back to batch", exact: true }).click();
    await expect(page.getByRole("heading", { name: "Batch results" })).toBeVisible();
  }
});
