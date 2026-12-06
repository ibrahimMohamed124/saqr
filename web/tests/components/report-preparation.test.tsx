// @vitest-environment jsdom
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import { createMockApi } from "@/lib/api/mock";
import { ApiError } from "@/lib/api/http";
import type { SaqrApi } from "@/lib/api/contracts";
import { ClientReportScreen } from "@/components/report/ClientReportScreen";

const context = vi.hoisted(() => ({ batchId: "", api: null as SaqrApi | null }));
vi.mock("@/lib/api", () => ({ getBrowserApi: () => context.api }));
vi.mock("next/navigation", () => ({
  useParams: () => ({ batchId: context.batchId }),
  useSearchParams: () => new URLSearchParams("demo=1"),
}));

async function fixture() {
  let now = 0;
  const api = createMockApi(() => now);
  const client = await api.createClient({ display_name: "Demo client" });
  const batch = await api.createBatch(client.id);
  await api.loadDemo(batch.id);
  now = 5000;
  context.batchId = batch.id;
  context.api = api;
  const user = userEvent.setup();
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return { api, user, mount: () => render(<QueryClientProvider client={queryClient}><ClientReportScreen /></QueryClientProvider>) };
}
const prepare = () => screen.findByRole("button", { name: "Prepare report" });

describe("report preparation recovery", () => {
  it("offers regeneration when the server reports a stale current version", async () => {
    const { api, user, mount } = await fixture();
    const get = api.getReport.bind(api);
    vi.spyOn(api, "getReport")
      .mockRejectedValueOnce(new ApiError("REPORT_STALE", 409))
      .mockImplementation(get);
    mount();
    await screen.findByText("Batch results changed. Prepare the current report.");
    await user.click(await prepare());
    await screen.findByRole("button", { name: "Preview report" });
    await expect(api.getReport(context.batchId, "en")).resolves.toMatchObject({ version: 1, is_current: true });
  });

  it("unlocks only after a fresh missing response and never auto-replays", async () => {
    const { api, user, mount } = await fixture();
    const read = vi.spyOn(api, "getReport");
    const generate = api.generateReport.bind(api);
    const write = vi.spyOn(api, "generateReport").mockImplementationOnce(async () => {
      read.mockRejectedValueOnce(new ApiError("NETWORK_ERROR", 0));
      throw new ApiError("NETWORK_ERROR", 0);
    }).mockImplementation(generate);
    mount();
    await user.click(await prepare());
    await screen.findByText("Couldn’t confirm report preparation. Refresh before trying again.");
    expect(screen.queryByRole("button", { name: "Prepare report" })).not.toBeInTheDocument();
    expect(write).toHaveBeenCalledTimes(1);
    // Unknown absence is not confirmation.
    read.mockRejectedValueOnce(new ApiError("RESOURCE_NOT_FOUND", 404));
    await user.click(screen.getByRole("button", { name: "Refresh report" }));
    await screen.findByText("Couldn’t confirm report preparation. Refresh before trying again.");
    expect(write).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole("button", { name: "Refresh report" }));
    expect(await prepare()).toBeEnabled();
    expect(write).toHaveBeenCalledTimes(1);
    await user.click(await prepare());
    await screen.findByRole("button", { name: "Preview report" });
    expect(write).toHaveBeenCalledTimes(2);
  });

  it("recovers a committed report whose write response was lost", async () => {
    const { api, user, mount } = await fixture();
    const generate = api.generateReport.bind(api);
    const write = vi.spyOn(api, "generateReport").mockImplementationOnce(async (...args) => {
      await generate(...args);
      throw new ApiError("NETWORK_ERROR", 0);
    });
    mount();
    await user.click(await prepare());
    await screen.findByRole("button", { name: "Preview report" });
    expect(write).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("button", { name: "Prepare report" })).not.toBeInTheDocument();
  });

  it("shows definitive rejection, not uncertainty, and permits explicit retry", async () => {
    const { api, user, mount } = await fixture();
    const write = vi.spyOn(api, "generateReport").mockRejectedValueOnce(new ApiError("BATCH_NOT_COMPLETE", 409));
    mount();
    await user.click(await prepare());
    await screen.findByText("Couldn’t prepare the report. Check the batch and try again.");
    await waitFor(() => expect(screen.getByRole("button", { name: "Prepare report" })).toBeEnabled());
    expect(write).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(/Couldn’t confirm report preparation/)).not.toBeInTheDocument();
    await user.click(await prepare());
    await screen.findByRole("button", { name: "Preview report" });
    expect(write).toHaveBeenCalledTimes(2);
  });
});
