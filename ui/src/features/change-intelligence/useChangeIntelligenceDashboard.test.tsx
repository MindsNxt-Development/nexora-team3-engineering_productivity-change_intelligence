import { act, renderHook, waitFor } from "@testing-library/react";
import { StrictMode, type ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { dashboard } from "@/features/change-intelligence/changeIntelligence.fixtures";
import {
  clearDashboardCache,
  useChangeIntelligenceDashboard,
} from "@/features/change-intelligence/useChangeIntelligenceDashboard";
import { getChangeIntelligenceDashboard } from "@/services/changeIntelligenceApi";
import type { PocDashboardResponse } from "@/types/changeIntelligence";

vi.mock("@/services/changeIntelligenceApi", () => ({
  getChangeIntelligenceDashboard: vi.fn(),
}));

function strict({ children }: { children: ReactNode }) {
  return <StrictMode>{children}</StrictMode>;
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

function withSource(label: string): PocDashboardResponse {
  return { ...dashboard, data_source: label };
}

describe("useChangeIntelligenceDashboard", () => {
  beforeEach(() => {
    clearDashboardCache();
    vi.mocked(getChangeIntelligenceDashboard).mockReset();
  });

  it("sends one request under React StrictMode while the first is pending", async () => {
    const pending = deferred<PocDashboardResponse>();
    vi.mocked(getChangeIntelligenceDashboard).mockReturnValue(pending.promise);

    const { result } = renderHook(
      () => useChangeIntelligenceDashboard({ repository: "acme/shop", dataMode: "hybrid" }),
      { wrapper: strict },
    );
    expect(result.current.loading).toBe(true);
    await act(async () => {
      pending.resolve(dashboard);
      await pending.promise;
    });
    await waitFor(() => expect(result.current.dashboard).toBe(dashboard));
    expect(getChangeIntelligenceDashboard).toHaveBeenCalledTimes(1);
    expect(result.current.loading).toBe(false);
  });

  it("shares one pending request between two components with the same selection", async () => {
    const pending = deferred<PocDashboardResponse>();
    vi.mocked(getChangeIntelligenceDashboard).mockReturnValue(pending.promise);

    const options = { repository: "acme/shop", pullRequest: 88, dataMode: "hybrid" as const };
    const first = renderHook(() => useChangeIntelligenceDashboard(options));
    const second = renderHook(() => useChangeIntelligenceDashboard(options));
    await act(async () => {
      pending.resolve(dashboard);
      await pending.promise;
    });
    await waitFor(() => expect(first.result.current.dashboard).toBe(dashboard));
    await waitFor(() => expect(second.result.current.dashboard).toBe(dashboard));
    expect(getChangeIntelligenceDashboard).toHaveBeenCalledTimes(1);
  });

  it("ignores a late response for a selection the component has left", async () => {
    const slow = deferred<PocDashboardResponse>();
    const fast = deferred<PocDashboardResponse>();
    vi.mocked(getChangeIntelligenceDashboard)
      .mockReturnValueOnce(slow.promise)
      .mockReturnValueOnce(fast.promise);

    const { result, rerender } = renderHook(
      ({ repository }: { repository: string }) =>
        useChangeIntelligenceDashboard({ repository, dataMode: "hybrid" }),
      { initialProps: { repository: "acme/old" } },
    );
    rerender({ repository: "acme/new" });
    await act(async () => {
      fast.resolve(withSource("new"));
      await fast.promise;
    });
    await waitFor(() => expect(result.current.dashboard?.data_source).toBe("new"));
    await act(async () => {
      slow.resolve(withSource("old"));
      await slow.promise;
    });
    expect(result.current.dashboard?.data_source).toBe("new");
    expect(getChangeIntelligenceDashboard).toHaveBeenCalledTimes(2);
  });

  it("does not update state after unmount", async () => {
    const pending = deferred<PocDashboardResponse>();
    vi.mocked(getChangeIntelligenceDashboard).mockReturnValue(pending.promise);
    const errors = vi.spyOn(console, "error").mockImplementation(() => undefined);

    const { unmount } = renderHook(() =>
      useChangeIntelligenceDashboard({ repository: "acme/shop", dataMode: "hybrid" }),
    );
    unmount();
    await act(async () => {
      pending.resolve(dashboard);
      await pending.promise;
    });
    expect(errors).not.toHaveBeenCalled();
    errors.mockRestore();
  });

  it("a refresh sends its own request instead of joining a pending plain load", async () => {
    const plain = deferred<PocDashboardResponse>();
    const refreshed = deferred<PocDashboardResponse>();
    vi.mocked(getChangeIntelligenceDashboard)
      .mockReturnValueOnce(plain.promise)
      .mockReturnValueOnce(refreshed.promise);

    const { result } = renderHook(() =>
      useChangeIntelligenceDashboard({ repository: "acme/shop", dataMode: "hybrid" }),
    );
    let refreshDone!: Promise<void>;
    act(() => {
      refreshDone = result.current.load({ refresh: true });
    });
    await act(async () => {
      plain.resolve(withSource("plain"));
      refreshed.resolve(withSource("refreshed"));
      await refreshDone;
    });
    expect(getChangeIntelligenceDashboard).toHaveBeenCalledTimes(2);
    expect(vi.mocked(getChangeIntelligenceDashboard).mock.calls[1][0]).toMatchObject({
      refresh: true,
    });
  });

  it("an analyse request does not join a pending plain load for the same PR", async () => {
    const plain = deferred<PocDashboardResponse>();
    const analysed = deferred<PocDashboardResponse>();
    vi.mocked(getChangeIntelligenceDashboard)
      .mockReturnValueOnce(plain.promise)
      .mockReturnValueOnce(analysed.promise);

    const { result } = renderHook(() =>
      useChangeIntelligenceDashboard({ pullRequest: 1, dataMode: "hybrid" }),
    );
    let analyseDone!: Promise<void>;
    act(() => {
      analyseDone = result.current.load({ analyse: true });
    });
    expect(result.current.analysing).toBe(true);
    await act(async () => {
      plain.resolve(withSource("plain"));
      analysed.resolve(withSource("analysed"));
      await analyseDone;
    });
    expect(getChangeIntelligenceDashboard).toHaveBeenCalledTimes(2);
    expect(vi.mocked(getChangeIntelligenceDashboard).mock.calls[1][0]).toMatchObject({
      analyse: true,
      pullRequest: 1,
    });
    expect(result.current.dashboard?.data_source).toBe("analysed");
    expect(result.current.analysing).toBe(false);
  });

  it("repeated Analyse clicks while one is pending send a single request", async () => {
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValueOnce(dashboard);
    const { result } = renderHook(() =>
      useChangeIntelligenceDashboard({ pullRequest: 1, dataMode: "hybrid" }),
    );
    await waitFor(() => expect(result.current.dashboard).toBe(dashboard));

    const pending = deferred<PocDashboardResponse>();
    vi.mocked(getChangeIntelligenceDashboard).mockReturnValue(pending.promise);
    let first!: Promise<void>;
    let second!: Promise<void>;
    act(() => {
      first = result.current.load({ analyse: true });
      second = result.current.load({ analyse: true });
    });
    await act(async () => {
      pending.resolve(withSource("analysed"));
      await Promise.all([first, second]);
    });
    expect(getChangeIntelligenceDashboard).toHaveBeenCalledTimes(2);
  });

  it("never sends analyse without a selected pull request", async () => {
    vi.mocked(getChangeIntelligenceDashboard).mockResolvedValue(dashboard);
    const { result } = renderHook(() => useChangeIntelligenceDashboard({ dataMode: "hybrid" }));
    await waitFor(() => expect(result.current.dashboard).toBe(dashboard));
    await act(async () => {
      await result.current.load({ analyse: true });
    });
    for (const [params] of vi.mocked(getChangeIntelligenceDashboard).mock.calls) {
      expect(params).not.toHaveProperty("analyse");
    }
  });
});
