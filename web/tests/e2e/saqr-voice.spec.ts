import { expect, test } from "@playwright/test";

test("verified Saqr speech requires a tap, highlights the matching field, preserves mood and stops on exit", async ({ page }) => {
  await page.addInitScript(() => {
    type FakeUtterance = { text: string; onstart?: (() => void) | null; onend?: (() => void) | null; onerror?: (() => void) | null };
    let current: FakeUtterance | undefined;
    Object.defineProperty(window, "SpeechSynthesisUtterance", { configurable: true, value: class {
      text: string;
      constructor(text: string) { this.text = text; }
    } });
    Object.defineProperty(window, "speechSynthesis", { configurable: true, value: {
      getVoices: () => [{ lang: "en-US", localService: true, default: true }],
      speak: (utterance: FakeUtterance) => {
        current = utterance; document.documentElement.dataset.spoken = utterance.text;
        utterance.onstart?.();
      },
      cancel: () => { current = undefined; document.documentElement.dataset.speechStopped = "yes"; },
    } });
    window.addEventListener("saqr-test-speech-end", () => { current?.onend?.(); current = undefined; });
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Try demo batch" }).click();
  await expect(page.getByRole("heading", { name: "Batch results" })).toBeVisible({ timeout: 15000 });
  await page.getByRole("link", { name: "Open DEMO-003" }).click();
  await expect(page.getByRole("button", { name: "Listen to Saqr" })).toBeVisible();
  // Clear the previous batch narration marker before testing the invoice tap.
  await page.evaluate(() => delete document.documentElement.dataset.spoken);
  await expect(page.locator("html")).not.toHaveAttribute("data-spoken", /.+/);
  await page.getByRole("button", { name: "Listen to Saqr" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-spoken", "Recorded VAT differs from the calculated amount.");
  await expect(page.locator("[data-saqr-art][data-speaking=true]:visible")).toHaveAttribute("data-mood", "suspicious");
  await expect(page.getByText("Page 2 of 2", { exact: true })).toBeVisible();
  await expect(page.locator("[data-canonical-page='1']:visible [data-field-overlay]")).toHaveClass(/ring-2/);
  await page.evaluate(() => window.dispatchEvent(new Event("saqr-test-speech-end")));
  await expect(page.getByRole("button", { name: "Listen to Saqr" })).toBeVisible();
  await expect(page.locator("[data-saqr-art][data-speaking=true]:visible")).toHaveCount(0);
  await page.getByRole("button", { name: "Listen to Saqr" }).click();
  await page.getByRole("button", { name: "Stop Saqr" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-speech-stopped", "yes");
  await page.evaluate(() => delete document.documentElement.dataset.speechStopped);
  await page.getByRole("button", { name: "Listen to Saqr" }).click();
  await page.getByRole("link", { name: "Back to batch", exact: true }).click();
  await expect(page.locator("html")).toHaveAttribute("data-speech-stopped", "yes");
  await page.getByRole("link", { name: "Open DEMO-006" }).click();
  await expect(page.getByRole("heading", { name: "Needs review" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Listen to Saqr" })).toBeVisible();
  await expect(page.getByRole("main").getByText("I couldn\'t verify all the evidence. Please review the original invoice before taking action.")).toBeVisible();
  await page.getByRole("button", { name: "Listen to Saqr" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-spoken", "I couldn\'t verify all the evidence. Please review the original invoice before taking action.");
  await expect(page.locator("[data-field-overlay]:visible")).toHaveCount(0);
});

test("missing local voice preserves transcript and does not invent speech", async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(window, "speechSynthesis", { configurable: true, value: { getVoices: () => [], addEventListener: () => {}, removeEventListener: () => {} } });
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Try demo batch" }).click();
  await expect(page.getByRole("heading", { name: "Batch results" })).toBeVisible({ timeout: 15000 });
  await page.getByRole("link", { name: "Open DEMO-003" }).click();
  await page.getByRole("button", { name: "Listen to Saqr" }).click();
  await expect(page.getByText("Voice unavailable on this device. Try again or read the explanation.", { exact: true }).filter({ visible: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Listen to Saqr" })).toBeVisible();
});


test("delayed local voice loading waits for voiceschanged and cancels stale requests", async ({ page }) => {
  await page.addInitScript(() => {
    let loaded = false;
    const events = new EventTarget();
    Object.defineProperty(window, "SpeechSynthesisUtterance", { configurable: true, value: class {
      text: string;
      constructor(text: string) { this.text = text; }
    } });
    Object.defineProperty(window, "speechSynthesis", { configurable: true, value: {
      getVoices: () => loaded ? [{ lang: "en-US", localService: true, default: true }] : [],
      addEventListener: events.addEventListener.bind(events),
      removeEventListener: events.removeEventListener.bind(events),
      speak: (utterance: { text: string; onstart?: () => void }) => {
        document.documentElement.dataset.spoken = utterance.text;
        utterance.onstart?.();
      },
      cancel: () => {},
    } });
    window.addEventListener("saqr-test-load-voices", () => {
      loaded = true;
      events.dispatchEvent(new Event("voiceschanged"));
    });
    window.addEventListener("saqr-test-reset-voices", () => { loaded = false; });
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Try demo batch" }).click();
  await expect(page.getByRole("heading", { name: "Batch results" })).toBeVisible({ timeout: 15000 });
  await page.getByRole("link", { name: "Open DEMO-003" }).click();
  await page.getByRole("button", { name: "Listen to Saqr" }).click();
  await expect(page.getByText("Loading device voices…", { exact: true }).filter({ visible: true })).toBeVisible();
  await page.getByRole("button", { name: "Stop Saqr" }).click();
  await page.evaluate(() => window.dispatchEvent(new Event("saqr-test-load-voices")));
  await expect(page.locator("html")).not.toHaveAttribute("data-spoken", /.+/);
  await page.evaluate(() => window.dispatchEvent(new Event("saqr-test-reset-voices")));
  await page.getByRole("button", { name: "Listen to Saqr" }).click();
  await expect(page.getByText("Loading device voices…", { exact: true }).filter({ visible: true })).toBeVisible();
  await page.evaluate(() => window.dispatchEvent(new Event("saqr-test-load-voices")));
  await expect(page.locator("html")).toHaveAttribute("data-spoken", "Recorded VAT differs from the calculated amount.");
  await expect(page.getByRole("button", { name: "Stop Saqr" })).toBeVisible();
});

test("terminal batch automatically narrates once, supports stop and replay, and does not repeat on filtering", async ({ page }) => {
  await page.addInitScript(() => {
    type FakeUtterance = { text: string; onstart?: () => void };
    Object.defineProperty(window, "SpeechSynthesisUtterance", { configurable: true, value: class {
      constructor(public text: string) {}
    } });
    Object.defineProperty(window, "speechSynthesis", { configurable: true, value: {
      getVoices: () => [{ lang: "en-US", localService: true, default: true }],
      speak: (utterance: FakeUtterance) => {
        const root = document.documentElement;
        root.dataset.speechCount = String(Number(root.dataset.speechCount ?? 0) + 1);
        root.dataset.spoken = utterance.text;
        utterance.onstart?.();
      },
      cancel: () => { document.documentElement.dataset.speechStopped = "yes"; },
    } });
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Try demo batch" }).click();
  await expect(page.getByRole("heading", { name: "Batch results" })).toBeVisible({ timeout: 15000 });
  await expect(page.locator("html")).toHaveAttribute("data-speech-count", "1");
  await expect(page.locator("html")).toHaveAttribute("data-spoken", /manual review.*could not be processed/);
  await expect(page.getByRole("button", { name: "Stop Saqr" })).toBeVisible();
  await page.getByRole("button", { name: "High (1)", exact: true }).click();
  await expect(page.locator("html")).toHaveAttribute("data-speech-count", "1");
  await page.getByRole("button", { name: "Stop Saqr" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-speech-stopped", "yes");
  await page.getByRole("button", { name: "Listen to Saqr" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-speech-count", "2");
  await page.evaluate(() => delete document.documentElement.dataset.speechStopped);
  await page.getByRole("link", { name: "Open DEMO-002" }).click();
  await expect(page.getByRole("heading", { name: "Invoice detail", exact: true })).toBeVisible();
  await expect(page.locator("html")).toHaveAttribute("data-speech-stopped", "yes");
  await expect(page.locator("html")).toHaveAttribute("data-speech-count", "2");
});
