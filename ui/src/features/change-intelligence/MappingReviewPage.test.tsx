import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";

import { MappingReviewPage } from "@/features/change-intelligence/MappingReviewPage";
import { AppShell } from "@/components/layout/AppShell";
import { ApiError } from "@/services/apiClient";
import * as mappingApi from "@/services/changeIntelligenceApi";
import type {
  MappingDecisionHistoryEntry,
  MappingReviewDetailResponse,
  MappingReviewItem,
  MappingReviewListResponse,
} from "@/types/changeIntelligence";

vi.mock("@/services/changeIntelligenceApi");

const baseItem: MappingReviewItem = {
  mapping_id: "pr_task:github:repository:ci-fixture:48",
  relationship_type: "pull_request_task",
  status: "pending_review",
  subject: {
    repository_id: "github:repository:ci-fixture",
    pull_request_id: "github:pull:ci-fixture:48",
    pull_request_number: 48,
    commit_sha: null,
    project_id: "team2:project:ci-fixture",
    task_id: null,
    employee_id: null,
  },
  original_association: {
    status: "ambiguous",
    method: "branch_and_pr_refs",
    task_id: null,
    project_id: null,
    repository_id: null,
    employee_id: null,
    candidate_source_ids: ["team2:task:ci-fixture", "team2:task:ci-fixture-subtask"],
    pull_request_references: [{ task_id: "team2:task:ci-fixture" }],
    branch_references: [{ task_id: "team2:task:ci-fixture-subtask" }],
    explanation: "Ambiguous task references require review.",
    association: null,
  },
  candidates: [
    {
      candidate_id: "task:team2:task:ci-fixture",
      target_entity_type: "task",
      target_entity_id: "team2:task:ci-fixture",
      provenance: {
        source_systems: ["team2", "github"],
        source_record_ids: ["team2:task:ci-fixture"],
        method: "branch_and_pr_refs",
        explanation: null,
      },
      explanation: "Candidate task from source association.",
      is_automatic_suggestion: true,
    },
    {
      candidate_id: "task:team2:task:ci-fixture-subtask",
      target_entity_type: "task",
      target_entity_id: "team2:task:ci-fixture-subtask",
      provenance: {
        source_systems: ["team2", "github"],
        source_record_ids: ["team2:task:ci-fixture-subtask"],
        method: "branch_and_pr_refs",
        explanation: null,
      },
      explanation: "Candidate subtask from source association.",
      is_automatic_suggestion: true,
    },
  ],
  current_override: null,
  latest_decision_id: "decision:seed",
  source_fingerprint: "abc123fingerprintvalue",
  source_changed_since_review: false,
  automatic_confirmed: false,
  version: 1,
  created_at: "2026-03-04T10:00:00+00:00",
  updated_at: "2026-03-04T10:00:00+00:00",
};

const conflictItem: MappingReviewItem = {
  ...baseItem,
  mapping_id: "pr_task:github:repository:ci-fixture:45",
  status: "conflict_requiring_review",
  subject: {
    ...baseItem.subject,
    pull_request_number: 45,
    pull_request_id: "github:pull:ci-fixture:45",
  },
};

const unresolvedItem: MappingReviewItem = {
  ...baseItem,
  mapping_id: "pr_task:github:repository:ci-fixture:44",
  status: "unresolved",
  candidates: [],
  original_association: {
    ...baseItem.original_association,
    status: "missing",
    explanation: "No task association available.",
    candidate_source_ids: [],
    pull_request_references: [],
    branch_references: [],
  },
  subject: {
    ...baseItem.subject,
    pull_request_number: 44,
    pull_request_id: "github:pull:ci-fixture:44",
  },
};

const confirmedItem: MappingReviewItem = {
  ...baseItem,
  mapping_id: "pr_task:github:repository:ci-fixture:48-confirmed",
  status: "confirmed_by_reviewer",
  current_override: {
    override_id: "override:1",
    mapping_id: "pr_task:github:repository:ci-fixture:48-confirmed",
    relationship_type: "pull_request_task",
    target_entity_type: "task",
    target_entity_id: "team2:task:ci-fixture",
    reviewer: {
      reviewer_id: "dev:reviewer:local",
      display_name: "Local Development Reviewer",
      authenticity: "development_test",
    },
    rationale: "Confirmed primary task.",
    created_at: "2026-03-04T11:00:00+00:00",
    decision_id: "decision:confirm",
  },
  version: 2,
};

const staleItem: MappingReviewItem = {
  ...confirmedItem,
  mapping_id: "pr_task:github:repository:ci-fixture:48-stale",
  source_changed_since_review: true,
};

const seedHistory: MappingDecisionHistoryEntry = {
  decision: {
    decision_id: "decision:seed",
    mapping_id: baseItem.mapping_id,
    action: "system_seed",
    previous_status: null,
    new_status: "pending_review",
    previous_decision_id: null,
    selected_candidate_id: null,
    corrected_target_entity_type: null,
    corrected_target_entity_id: null,
    reviewer: null,
    rationale: "Discovered from current provider source associations.",
    reopen_reason: null,
    source_identifiers: ["github:repository:ci-fixture"],
    source_fingerprint: "abc123fingerprintvalue",
    decided_at: "2026-03-04T10:00:00+00:00",
  },
  original_association_snapshot: baseItem.original_association,
  previous_override: null,
  new_override: null,
};

function listResponse(items: MappingReviewItem[]): MappingReviewListResponse {
  return { items, total: items.length, storage: "in_memory_dev" };
}

function detailResponse(
  item: MappingReviewItem,
  history: MappingDecisionHistoryEntry[] = [seedHistory],
): MappingReviewDetailResponse {
  return { item, history, storage: "in_memory_dev" };
}

function mockList(items: MappingReviewItem[]) {
  vi.mocked(mappingApi.listMappingReviews).mockImplementation(async (params = {}) => {
    let filtered = items;
    if (!params.include_automatic) {
      filtered = filtered.filter((item) => item.status !== "confirmed_automatically");
    }
    if (params.status) {
      filtered = filtered.filter((item) => item.status === params.status);
    }
    if (params.relationship_type) {
      filtered = filtered.filter((item) => item.relationship_type === params.relationship_type);
    }
    return listResponse(filtered);
  });
}

async function renderPage() {
  render(
    <MemoryRouter>
      <MappingReviewPage />
    </MemoryRouter>,
  );
  await waitFor(() => {
    expect(screen.getByTestId("mapping-review-page")).toBeInTheDocument();
  });
}

describe("MappingReviewPage", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    mockList([baseItem, conflictItem, unresolvedItem, confirmedItem, staleItem]);
    vi.mocked(mappingApi.getMappingReview).mockImplementation(async (mappingId) => {
      const item = [baseItem, conflictItem, unresolvedItem, confirmedItem, staleItem].find(
        (entry) => entry.mapping_id === mappingId,
      );
      if (!item) {
        throw new ApiError("Not found", 404, { code: "ci_mapping_not_found" });
      }
      return detailResponse(item);
    });
    vi.mocked(mappingApi.getMappingReviewHistory).mockResolvedValue({
      mapping_id: baseItem.mapping_id,
      entries: [seedHistory],
      storage: "in_memory_dev",
    });
  });

  it("renders the mapping review page with overview counts", async () => {
    await renderPage();
    expect(screen.getByRole("heading", { name: "Mapping Review" })).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByTestId("overview-total")).toHaveTextContent("5");
    });
    expect(screen.getByTestId("overview-pending")).toHaveTextContent("1");
    expect(screen.getByTestId("overview-conflicts")).toHaveTextContent("1");
    expect(screen.getByTestId("overview-unresolved")).toHaveTextContent("1");
    expect(screen.getByTestId("overview-confirmed")).toHaveTextContent("2");
    expect(screen.getByTestId("overview-stale")).toHaveTextContent("1");
  });

  it("shows loading state while the list request is in flight", async () => {
    const resolvers: Array<(value: MappingReviewListResponse) => void> = [];
    vi.mocked(mappingApi.listMappingReviews).mockImplementation(
      () =>
        new Promise((resolve) => {
          resolvers.push(resolve);
        }),
    );
    render(
      <MemoryRouter>
        <MappingReviewPage />
      </MemoryRouter>,
    );
    expect(screen.getByTestId("mapping-list-loading")).toBeInTheDocument();
    await waitFor(() => {
      expect(resolvers.length).toBeGreaterThanOrEqual(2);
    });
    for (const resolve of resolvers) {
      resolve(listResponse([baseItem]));
    }
    await waitFor(() => {
      expect(screen.queryByTestId("mapping-list-loading")).not.toBeInTheDocument();
    });
  });

  it("shows empty state when no mappings match", async () => {
    mockList([]);
    await renderPage();
    expect(await screen.findByTestId("mapping-list-empty")).toBeInTheDocument();
  });

  it("shows API error and retries", async () => {
    vi.mocked(mappingApi.listMappingReviews)
      .mockRejectedValueOnce(new ApiError("CI store unavailable", 503))
      .mockRejectedValueOnce(new ApiError("CI store unavailable", 503))
      .mockImplementation(async () => listResponse([baseItem]));
    await renderPage();
    expect(await screen.findByTestId("mapping-list-error")).toHaveTextContent(
      "CI store unavailable",
    );
    await userEvent.click(screen.getByTestId("mapping-list-retry"));
    await waitFor(() => {
      expect(screen.getByTestId("mapping-list-table")).toBeInTheDocument();
    });
  });

  it("renders mapping list rows", async () => {
    await renderPage();
    const table = await screen.findByTestId("mapping-list-table");
    expect(within(table).getByText(baseItem.mapping_id)).toBeInTheDocument();
    expect(within(table).getAllByText("PR → Task").length).toBeGreaterThan(0);
  });

  it("filters by status via the API", async () => {
    await renderPage();
    await userEvent.selectOptions(screen.getByTestId("filter-status"), "pending_review");
    await waitFor(() => {
      const calls = vi.mocked(mappingApi.listMappingReviews).mock.calls;
      expect(
        calls.some((call) => call[0]?.status === "pending_review"),
      ).toBe(true);
    });
  });

  it("filters by relationship type via the API", async () => {
    await renderPage();
    await userEvent.selectOptions(
      screen.getByTestId("filter-relationship"),
      "pull_request_task",
    );
    await waitFor(() => {
      const calls = vi.mocked(mappingApi.listMappingReviews).mock.calls;
      expect(
        calls.some((call) => call[0]?.relationship_type === "pull_request_task"),
      ).toBe(true);
    });
  });

  it("filters by text query client-side", async () => {
    await renderPage();
    await screen.findByTestId("mapping-list-table");
    await userEvent.type(screen.getByTestId("filter-text"), "ci-fixture:45");
    expect(screen.getByText(conflictItem.mapping_id)).toBeInTheDocument();
    expect(screen.queryByText(baseItem.mapping_id)).not.toBeInTheDocument();
  });

  it("opens mapping detail with evidence and history", async () => {
    await renderPage();
    await userEvent.click(screen.getByTestId(`open-mapping-${baseItem.mapping_id}`));
    expect(await screen.findByTestId("mapping-detail")).toBeInTheDocument();
    expect(screen.getByTestId("detail-mapping-id")).toHaveTextContent(baseItem.mapping_id);
    expect(screen.getByTestId("evidence-source")).toBeInTheDocument();
    expect(screen.getByTestId("evidence-automatic")).toBeInTheDocument();
    expect(screen.getByTestId("evidence-review")).toBeInTheDocument();
    expect(screen.getByTestId("evidence-effective")).toBeInTheDocument();
    expect(screen.getByTestId("detail-awaiting-note")).toBeInTheDocument();
    expect(screen.getByTestId("mapping-history-list")).toBeInTheDocument();
    expect(screen.getByText("system_seed")).toBeInTheDocument();
  });

  it("shows stale mapping indicators", async () => {
    await renderPage();
    expect(await screen.findByTestId(`stale-badge-${staleItem.mapping_id}`)).toBeInTheDocument();
    await userEvent.click(screen.getByTestId(`open-mapping-${staleItem.mapping_id}`));
    expect(await screen.findByTestId("detail-stale-flag")).toBeInTheDocument();
  });

  it("validates required rationale before confirm", async () => {
    await renderPage();
    await userEvent.click(screen.getByTestId(`open-mapping-${baseItem.mapping_id}`));
    await screen.findByTestId("mapping-actions");
    await userEvent.click(screen.getByTestId("action-confirm"));
    await userEvent.click(screen.getByTestId("action-submit"));
    expect(screen.getByTestId("action-error")).toHaveTextContent("Rationale is required.");
    expect(mappingApi.confirmMappingReview).not.toHaveBeenCalled();
  });

  it("confirms a mapping and refreshes detail/history", async () => {
    const confirmed = {
      ...baseItem,
      status: "confirmed_by_reviewer" as const,
      version: 2,
      current_override: confirmedItem.current_override,
    };
    const confirmHistory: MappingDecisionHistoryEntry[] = [
      seedHistory,
      {
        decision: {
          ...seedHistory.decision,
          decision_id: "decision:confirm",
          action: "confirm",
          previous_status: "pending_review",
          new_status: "confirmed_by_reviewer",
          reviewer: confirmedItem.current_override!.reviewer,
          rationale: "Looks correct.",
          decided_at: "2026-03-04T12:00:00+00:00",
        },
        original_association_snapshot: baseItem.original_association,
        previous_override: null,
        new_override: confirmedItem.current_override,
      },
    ];
    vi.mocked(mappingApi.confirmMappingReview).mockResolvedValue(
      detailResponse(confirmed, confirmHistory),
    );

    await renderPage();
    await userEvent.click(screen.getByTestId(`open-mapping-${baseItem.mapping_id}`));
    await userEvent.click(await screen.findByTestId("action-confirm"));
    await userEvent.selectOptions(
      screen.getByTestId("candidate-select"),
      "task:team2:task:ci-fixture",
    );
    await userEvent.type(screen.getByTestId("rationale-input"), "Looks correct.");
    await userEvent.click(screen.getByTestId("action-submit"));

    await waitFor(() => {
      expect(mappingApi.confirmMappingReview).toHaveBeenCalledTimes(1);
    });
    const payload = vi.mocked(mappingApi.confirmMappingReview).mock.calls[0][1];
    expect(payload.idempotency_key).toBeTruthy();
    expect(payload.expected_version).toBe(1);
    expect(payload.reviewer.authenticity).toBe("development_test");
    expect(await screen.findByTestId("action-success")).toBeInTheDocument();
    expect(screen.getByText("confirm")).toBeInTheDocument();
  });

  it("rejects a mapping", async () => {
    const rejected = { ...baseItem, status: "rejected_by_reviewer" as const, version: 2 };
    vi.mocked(mappingApi.rejectMappingReview).mockResolvedValue(detailResponse(rejected));
    await renderPage();
    await userEvent.click(screen.getByTestId(`open-mapping-${baseItem.mapping_id}`));
    await userEvent.click(await screen.findByTestId("action-reject"));
    await userEvent.type(screen.getByTestId("rationale-input"), "Not enough evidence.");
    await userEvent.click(screen.getByTestId("action-submit"));
    await waitFor(() => {
      expect(mappingApi.rejectMappingReview).toHaveBeenCalledTimes(1);
    });
  });

  it("corrects a mapping", async () => {
    const corrected = {
      ...baseItem,
      status: "confirmed_by_reviewer" as const,
      version: 2,
      current_override: {
        ...confirmedItem.current_override!,
        target_entity_id: "team2:task:ci-fixture-subtask",
        rationale: "Use subtask.",
      },
    };
    vi.mocked(mappingApi.correctMappingReview).mockResolvedValue(detailResponse(corrected));
    await renderPage();
    await userEvent.click(screen.getByTestId(`open-mapping-${baseItem.mapping_id}`));
    await userEvent.click(await screen.findByTestId("action-correct"));
    await userEvent.type(
      screen.getByTestId("correct-target-id"),
      "team2:task:ci-fixture-subtask",
    );
    await userEvent.type(screen.getByTestId("rationale-input"), "Use subtask.");
    await userEvent.click(screen.getByTestId("action-submit"));
    await waitFor(() => {
      expect(mappingApi.correctMappingReview).toHaveBeenCalledTimes(1);
    });
  });

  it("reopens a reviewed mapping", async () => {
    const reopened = { ...confirmedItem, status: "pending_review" as const, version: 3 };
    vi.mocked(mappingApi.reopenMappingReview).mockResolvedValue(detailResponse(reopened));
    await renderPage();
    await userEvent.click(screen.getByTestId(`open-mapping-${confirmedItem.mapping_id}`));
    await userEvent.click(await screen.findByTestId("action-reopen"));
    await userEvent.type(screen.getByTestId("rationale-input"), "Need another pass.");
    await userEvent.type(screen.getByTestId("reopen-reason-input"), "Source still ambiguous.");
    await userEvent.click(screen.getByTestId("action-submit"));
    await waitFor(() => {
      expect(mappingApi.reopenMappingReview).toHaveBeenCalledTimes(1);
    });
  });

  it("prevents duplicate submission while an action is in flight", async () => {
    const resolvers: Array<(value: MappingReviewDetailResponse) => void> = [];
    vi.mocked(mappingApi.confirmMappingReview).mockImplementation(
      () =>
        new Promise((resolve) => {
          resolvers.push(resolve);
        }),
    );
    await renderPage();
    await userEvent.click(screen.getByTestId(`open-mapping-${baseItem.mapping_id}`));
    await userEvent.click(await screen.findByTestId("action-confirm"));
    await userEvent.selectOptions(
      screen.getByTestId("candidate-select"),
      "task:team2:task:ci-fixture",
    );
    await userEvent.type(screen.getByTestId("rationale-input"), "Confirm once.");
    const submit = screen.getByTestId("action-submit");
    await userEvent.click(submit);
    expect(submit).toBeDisabled();
    await userEvent.click(submit);
    expect(mappingApi.confirmMappingReview).toHaveBeenCalledTimes(1);
    await waitFor(() => {
      expect(resolvers.length).toBe(1);
    });
    resolvers[0](
      detailResponse({ ...baseItem, status: "confirmed_by_reviewer", version: 2 }),
    );
    await waitFor(() => {
      expect(screen.getByTestId("action-success")).toBeInTheDocument();
    });
  });

  it("surfaces API failure for review actions", async () => {
    vi.mocked(mappingApi.confirmMappingReview).mockRejectedValue(
      new ApiError("Version conflict", 409, { code: "ci_mapping_version_conflict" }),
    );
    await renderPage();
    await userEvent.click(screen.getByTestId(`open-mapping-${baseItem.mapping_id}`));
    await userEvent.click(await screen.findByTestId("action-confirm"));
    await userEvent.selectOptions(
      screen.getByTestId("candidate-select"),
      "task:team2:task:ci-fixture",
    );
    await userEvent.type(screen.getByTestId("rationale-input"), "Confirm.");
    await userEvent.click(screen.getByTestId("action-submit"));
    expect(await screen.findByTestId("action-error")).toHaveTextContent("Version conflict");
  });

  it("keeps mapping review out of the primary navigation", () => {
    render(
      <MemoryRouter initialEntries={["/change-intelligence/pull-requests/88"]}>
        <AppShell />
      </MemoryRouter>,
    );
    const nav = screen.getByRole("navigation", { name: "Primary" });
    expect(within(nav).queryByRole("link", { name: /Mapping Review/i })).not.toBeInTheDocument();
    expect(within(nav).getByRole("link", { name: /Change Intelligence/i })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });
});
