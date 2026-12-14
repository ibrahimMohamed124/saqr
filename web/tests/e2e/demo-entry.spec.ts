import { expect, test } from "@playwright/test";

test("demo button opens eight prepared invoices and shows terminal progress", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Try demo batch" }).click();
  await expect(page).toHaveURL(/\/batches\/[^/]+/);
  await expect(page.getByRole("heading", { name: /^Batch (progress|results)$/ })).toBeVisible();
  await expect(page.getByText("Demo batch", { exact: true })).toBeVisible();
  await expect(page.getByText("8/8", { exact: true })).toBeVisible({ timeout: 15000 });
  await expect(page.getByText("DEMO-008", { exact: true })).toBeVisible();
  await expect(page.getByText(/1,250\.00/)).toBeVisible();
  await expect(page.getByText(/mock mode|coming next/i)).toHaveCount(0);
  await page.reload();
  await expect(page.getByText("This batch link is invalid or no longer available.")).toBeVisible();
});
