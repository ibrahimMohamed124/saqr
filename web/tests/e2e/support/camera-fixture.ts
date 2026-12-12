import { expect, type Page } from "@playwright/test";

export async function installCameraFixture(page: Page, mode: "live" | "denied" | "unsupported" | "late" | "deferred-denied") {
  await page.addInitScript((mode) => {
    if (mode === "unsupported") {
      Object.defineProperty(navigator, "mediaDevices", { configurable: true, value: undefined });
      return;
    }
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: {
        getUserMedia: async (constraints: MediaStreamConstraints) => {
          if (constraints.audio !== false) throw new Error("Camera must not request audio");
          if (mode === "deferred-denied") {
            await new Promise<void>(resolve => {
              window.addEventListener("saqr-test-deny-camera", () => resolve(), { once: true });
              document.documentElement.dataset.cameraRequested = "true";
            });
            throw new DOMException("Permission denied", "NotAllowedError");
          }
          if (mode === "denied") throw new DOMException("Permission denied", "NotAllowedError");
          const canvas = document.createElement("canvas");
          canvas.width = 640; canvas.height = 480;
          // Keep the synthetic source composited at its native frame size in WebKit.
          // It is fixed, nearly transparent, and ignores pointer events, so it cannot
          // affect layout or interfere with scanner interactions.
          canvas.setAttribute("aria-hidden", "true");
          canvas.style.cssText = "position:fixed;left:0;top:0;width:640px;height:480px;opacity:.01;pointer-events:none;z-index:2147483647";
          document.body.append(canvas);
          const context = canvas.getContext("2d");
          if (!context) { canvas.remove(); throw new Error("Synthetic canvas unavailable"); }
          let frame = 0;
          function paint() {
            if (!context) return;
            context.fillStyle = "#eee"; context.fillRect(0, 0, 640, 480);
            context.fillStyle = "#163b3a"; context.fillRect(40, 40, 560, 50);
            context.fillRect(40, 120, 300 + frame++ % 20, 12);
          }
          paint();
          let stream: MediaStream;
          try { stream = canvas.captureStream(15); } catch (error) { canvas.remove(); throw error; }
          const track = stream.getVideoTracks()[0];
          const stop = track.stop.bind(track);
          const timer = window.setInterval(() => {
            paint();
            (track as CanvasCaptureMediaStreamTrack).requestFrame?.();
          }, 70);
          track.stop = () => {
            clearInterval(timer); stop(); canvas.remove();
            document.documentElement.dataset.cameraStopped = "true";
          };
          document.documentElement.dataset.cameraRequested = "true";
          if (mode === "late") {
            await new Promise<void>(resolve => window.setTimeout(resolve, 1800));
          }
          return stream;
        },
      },
    });
  }, mode);
}

export async function openScanner(page: Page) {
  await page.goto("/clients");
  await page.getByRole("radio", { name: "Example Al Noor Trading" }).check();
  await page.getByRole("button", { name: "Open camera" }).click();
  await expect(page).toHaveURL(/\/batches\/[^/]+\/scan$/);
}

// Media startup is asynchronous, especially on a cold CI runner. Require a
// decoded frame AND the real enabled shutter; never force-click a disabled CTA.
export async function waitForLiveCamera(page: Page) {
  const shutter = page.getByRole("button", { name: "Take photo", exact: true });
  await expect.poll(() => page.evaluate(() => {
    const video = document.querySelector<HTMLVideoElement>("[data-camera-viewfinder] video");
    const button = document.querySelector<HTMLButtonElement>('button[aria-label="Take photo"]');
    return {
      requested: document.documentElement.dataset.cameraRequested === "true",
      frameReady: !!video && video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA &&
        video.videoWidth === 640 && video.videoHeight === 480 && !video.paused,
      shutterEnabled: !!button && !button.disabled,
    };
  }), { timeout: 15000, message: "Synthetic camera must produce a decoded frame and enable the shutter" })
    .toEqual({ requested: true, frameReady: true, shutterEnabled: true });
  await expect(shutter).toBeEnabled();
  return shutter;
}
