import { expect, test } from "@playwright/test";

test("welcome, risk tile and invoice callout follow deterministic moods", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/");
  await expect(page.locator("[data-saqr-art][data-mood=wave]:visible")).toBeVisible();
  await page.getByRole("button", { name: "Try demo batch" }).click();
  await expect(page.getByRole("heading", { name: "Batch results" })).toBeVisible({ timeout: 15000 });
  // Next cacheComponents can retain inactive routes in hidden DOM.
  // Assert one visible character, not one SVG across cached routes.
  const art = page.locator("[data-saqr-art]:visible");
  await expect(art).toHaveCount(1);
  await expect(page.getByRole("heading", { name: "Saqr says", exact: true })).toBeVisible();
  await expect(page.getByRole("region", { name: "Batch VAT at risk" }).locator("[data-saqr-art]:visible")).toHaveCount(0);
  await expect(art).toHaveAttribute("data-mood", "alarmed");
  await expect(art.locator("[data-risk-mark]")).toHaveCount(1);
  await expect.poll(() => art.evaluate(el => el.getAnimations({ subtree: true }).length)).toBe(0);
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await expect(art.locator(".saqr-body-motion")).toHaveCSS("animation-name", "saqr-alert");
  await expect(art.locator(".saqr-reaction-wing-right")).toHaveCSS("animation-name", "saqr-flap-right");
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.getByRole("link", { name: "Open DEMO-003" }).click();
  await expect(page.getByRole("heading", { name: "Saqr says" })).toBeVisible();
  await expect(art).toHaveCount(1);
  await expect(art).toHaveAttribute("data-mood", "suspicious");
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await expect(art.locator(".saqr-body-motion")).toHaveCSS("animation-name", "saqr-inspect-lean");
  await expect(art.locator(".saqr-suspicious-head")).toHaveCSS("animation-name", "saqr-scrutinize");
  await expect(art.locator(".saqr-risk-mark")).toHaveCSS("animation-name", "saqr-question");
  await page.emulateMedia({ reducedMotion: "reduce" });
  await expect.poll(() => art.evaluate(el => el.getAnimations({ subtree: true }).length)).toBe(0);
  await expect(page.getByRole("heading", { name: "How Saqr checked" })).toHaveCount(0);
  await page.getByRole("link", { name: "Back to batch", exact: true }).click();
  await page.getByRole("link", { name: "Open DEMO-001" }).click();
  await expect(page.getByRole("heading", { name: "Saqr says" })).toBeVisible();
  await expect(art).toHaveCount(1);
  await expect(art).toHaveAttribute("data-mood", "calm");
  await page.getByRole("link", { name: "Back to batch", exact: true }).click();
  await page.getByRole("link", { name: "Open DEMO-006" }).click();
  await expect(page.getByRole("heading", { name: "Needs review" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Saqr says", exact: true })).toBeVisible();
  await expect(art).toHaveCount(1);
  await expect(art).toHaveAttribute("data-mood", "calm");
});
