import { expect, test } from "@playwright/test";
import { installCameraFixture, openScanner, waitForLiveCamera } from "./support/camera-fixture";

test("mock camera stays usable without pretending to run live OCR", async ({page}) => {
  await installCameraFixture(page,"live");
  await openScanner(page);
  const shutter = await waitForLiveCamera(page);
  await expect(page.getByRole("button",{name:"Enable live VAT preview"})).toHaveCount(0);
  await expect(page.locator("[data-live-preview-box]")).toHaveCount(0);
  await shutter.click();
  await expect(page.getByText("1 captured",{exact:true})).toBeVisible();
});
