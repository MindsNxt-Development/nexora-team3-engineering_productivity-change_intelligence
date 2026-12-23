import { render } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";

import { ChangeIntelligencePage } from "@/features/change-intelligence/ChangeIntelligencePage";
import { PullRequestReportPage } from "@/features/change-intelligence/PullRequestReportPage";
import type { PocDashboardResponse, PocPullRequest } from "@/types/changeIntelligence";

export function pullRequest(
  partial: Partial<PocPullRequest> &
    Pick<PocPullRequest, "pull_request_number" | "title" | "readiness_status">,
): PocPullRequest {
  const number = partial.pull_request_number;
  return {
    id: `repo:${number}`,
    repository_name: "shopcore/checkout",
    source_branch: "feature/checkout-inventory",
    target_branch: "main",
    author: "checkout-owner",
    created_at: "2026-03-02T09:00:00Z",
    state: "open",
    organization_id: null,
    organization_name: null,
    team_id: null,
    team_name: null,
    project_id: null,
    project_name: null,
    employee_id: null,
    employee_name: null,
    task_id: null,
    task_title: null,
    files_changed: 0,
    lines_added: 0,
    lines_deleted: 0,
    risk_level: null,
    risk_score: null,
    last_run_at: "2026-03-02T10:00:00Z",
    report_generated_at: "2026-03-02T09:30:00Z",
    files: [],
    task: {
      task_id: null,
      title: null,
      description: null,
      category: null,
      mapping_status: "missing",
      mapping_method: "none",
      mapping_explanation: "No explicit task mapping was supplied.",
      explicit_mapping: false,
    },
    scope: {
      within_scope: null,
      summary: null,
      out_of_scope_paths: [],
      in_scope_paths: [],
      partially_related_paths: [],
      uncertain_paths: [],
      requirements_covered: [],
      requirements_not_covered: [],
      missing_evidence: ["Task mapping was not supplied."],
      other_tasks: [],
      declared_task_dependencies: [],
      task_requirements: [],
      files: [],
      semantic: null,
    },
    change_summary: null,
    impact: {
      available: false,
      status: "unavailable",
      status_explanation: null,
      coverage_gaps: [],
      explanation: "Impact analysis is unavailable.",
      edges: [],
      unresolved: [],
      limitations: [],
    },
    risk: {
      available: false,
      level: null,
      score: null,
      explanation: "Risk assessment is unavailable.",
      coverage_ratio: null,
      coverage_explanation: null,
      meets_minimum_coverage: null,
      unscored_dimensions: [],
      dimensions: [],
      limitations: [],
    },
    tests: [],
    validation: {
      available: false,
      explanation: "Validation evidence is unavailable.",
      checks: [],
      missing_evidence: ["No CI check records were supplied."],
      limitations: [],
    },
    readiness: {
      available: partial.readiness_status !== null,
      status: partial.readiness_status,
      summary: partial.readiness_status ? `Decision ${partial.readiness_status}` : null,
      explanation: partial.readiness_status
        ? `Because ${partial.readiness_status}`
        : "Readiness was not produced.",
      blockers: [],
      conditions: [],
      missing_evidence:
        partial.readiness_status === "insufficient_evidence"
          ? [{ title: "Task mapping unavailable", detail: "No explicit mapping was supplied." }]
          : [],
      rationale: [],
    },
    report_sections: [
      {
        section_id: "readiness",
        title: "Readiness",
        present: true,
        evidence_accepted: partial.readiness_status === "conditionally_ready",
        summary: "Stored report section.",
        facts: [],
      },
    ],
    stages: [],
    limitations: [],
    ...partial,
  };
}

export const TASK_ID = "team2:task:checkout-inventory-reservation";

const pr88 = pullRequest({
  pull_request_number: 88,
  title: "Reserve inventory when checkout starts",
  readiness_status: "conditionally_ready",
  organization_id: "org-shopcore",
  organization_name: "Shopcore",
  team_id: "team-checkout",
  team_name: "Checkout Experience",
  project_id: "proj-commerce",
  project_name: "Shopcore commerce",
  employee_id: "emp-mina",
  employee_name: "Mina Assignee",
  head_revision: "2222222222222222222222222222222222222222",
  task_id: TASK_ID,
  task_title: "Reserve inventory during checkout",
  risk_level: "medium",
  risk_score: 26.64,
  files_changed: 3,
  lines_added: 12,
  lines_deleted: 2,
  change_summary:
    "2 changed file(s); diff completeness=complete; 1 commit(s); 3 contributor identity(ies).",
  files: [
    {
      path: "shopcore/checkout.py",
      change_type: "modified",
      additions: 8,
      deletions: 2,
      summary: `Diff and path evidence overlap multiple tokens from explicit task requirements (req:title:${TASK_ID}, req:ac:${TASK_ID}:1).`,
    },
    {
      path: "shopcore/orders.py",
      change_type: "added",
      additions: 4,
      deletions: 0,
      summary: `Diff and path evidence overlap multiple tokens from explicit task requirements (req:description:${TASK_ID}).`,
    },
  ],
  task: {
    task_id: TASK_ID,
    title: "Reserve inventory during checkout",
    description: "Checkout must reserve inventory through the order service.",
    category: "in_progress",
    mapping_status: "resolved",
    mapping_method: "pull_request_metadata",
    mapping_explanation: "Resolved from an explicit source-owned task ID.",
    explicit_mapping: true,
  },
  scope: {
    within_scope: "in_scope",
    summary: "All analyzed files were classified in-scope.",
    out_of_scope_paths: [],
    in_scope_paths: ["shopcore/checkout.py", "shopcore/orders.py"],
    partially_related_paths: [],
    uncertain_paths: [],
    requirements_covered: ["Checkout calls inventory reservation."],
    requirements_not_covered: ["Inventory reservation creates an order."],
    missing_evidence: [],
    other_tasks: [],
    declared_task_dependencies: [],
    task_requirements: ["Implement inventory reservation during checkout"],
    files: [
      {
        path: "shopcore/checkout.py",
        classification: "in_scope",
        certainty: "high",
        explanation: "Diff and path evidence overlap multiple tokens from explicit task requirements.",
        matched_requirements: [
          { statement: "Implement inventory reservation during checkout", shared_terms: ["checkout", "inventory"] },
        ],
        unmatched_requirements: [],
        changed_symbols: [{ name: "checkout", kind: "function", change: "modified" }],
        commit_messages: ["Reserve stock per order line during checkout"],
        uncertainty_reasons: [],
      },
      {
        path: "shopcore/orders.py",
        classification: "in_scope",
        certainty: "high",
        explanation: "Diff and path evidence overlap multiple tokens from explicit task requirements.",
        matched_requirements: [],
        unmatched_requirements: [],
        changed_symbols: [
          { name: "Order", kind: "class", change: "added" },
          { name: "Order.__init__", kind: "method", change: "added" },
          { name: "OrderLine", kind: "class", change: "added" },
          { name: "OrderLine.__init__", kind: "method", change: "added" },
        ],
        commit_messages: [],
        uncertainty_reasons: [],
      },
    ],
    semantic: {
      available: true,
      overall: "fully_addressed",
      scope_decision: {
        scope_verdict: "in_scope",
        confidence: "high",
        fulfilment_summary: {},
        limitations: [],
        cross_task_impacts: [
          {
            task_id: "team2:task:export-orders",
            title: "Export orders",
            status: "To Do",
            repository: "example/shop",
            impact_type: "implements_other_task",
            delivery: "partially",
            missing: "header row not included",
            evidence: [
              {
                file: "shopcore/orders.py",
                symbol: "export_orders",
                line: "def export_orders():",
                line_number: 12,
              },
            ],
            reason: "The pull request adds the export this task asks for.",
            confidence: "medium",
          },
          {
            task_id: "team2:task:other-repo",
            title: "Other repository task",
            status: "To Do",
            repository: "example/other",
            impact_type: "no_impact",
            evidence: [],
            reason: "different repository",
            confidence: "high",
          },
        ],
      },
      summary:
        "Evaluated 5 functional requirement(s). Overall semantic scope: fully_addressed. Counts of matched requirements are not treated as implementation completeness.",
      in_scope_files: ["shopcore/checkout.py", "shopcore/inventory.py"],
      partially_in_scope_files: [],
      out_of_scope_files: [],
      limitations: [],
      requirements: [
        {
          statement: "Implement inventory reservation during checkout",
          classification: "implements",
          certainty: "high",
          explanation:
            "Diff evidence demonstrates the required behaviour (reserve inventory / create reservation, checkout calls inventory reservation).",
          source_kind: "acceptance_criterion",
          expected_behaviour: "Reserve inventory during checkout",
          decision_explanation:
            "Diff evidence demonstrates the required behaviour (reserve inventory / create reservation, checkout calls inventory reservation).",
          supported_behaviours: [
            "reserve inventory / create reservation",
            "checkout calls inventory reservation",
          ],
          unsupported_behaviours: [],
          missing_behaviour: [],
          files: ["shopcore/checkout.py", "shopcore/inventory.py"],
          symbols: ["checkout", "reserve"],
          direct_evidence: [
            "Behaviour in shopcore/checkout.py: from shopcore.inventory import reserve",
            "Behaviour in shopcore/inventory.py: def reserve(order_id, lines)",
          ],
          indirect_evidence: [],
          missing_evidence: [],
          assertion_evidence: [],
          limitations: [],
          evidence_items: [
            {
              kind: "diff",
              role: "direct",
              path: "shopcore/checkout.py",
              excerpt: "from shopcore.inventory import reserve",
              novelty: "introduced_by_pr",
              provenance: "changed_diff_match",
            },
            {
              kind: "diff",
              role: "direct",
              path: "shopcore/inventory.py",
              excerpt: "def reserve(order_id, lines)",
              novelty: "introduced_by_pr",
              provenance: "changed_diff_match",
            },
          ],
        },
        {
          statement: "Checkout calls inventory reservation for each order line.",
          classification: "implements",
          certainty: "high",
          explanation:
            "Diff evidence demonstrates the required behaviour (reserve inventory / create reservation, checkout calls inventory reservation).",
          source_kind: "acceptance_criterion",
          expected_behaviour: "Call inventory reservation for each order line",
          decision_explanation:
            "Diff evidence demonstrates the required behaviour (reserve inventory / create reservation, checkout calls inventory reservation).",
          supported_behaviours: [
            "reserve inventory / create reservation",
            "checkout calls inventory reservation",
          ],
          unsupported_behaviours: [],
          missing_behaviour: [],
          files: ["shopcore/checkout.py", "shopcore/inventory.py"],
          symbols: ["checkout", "reserve"],
          direct_evidence: [
            "Behaviour in shopcore/checkout.py: from shopcore.inventory import reserve",
          ],
          indirect_evidence: [],
          missing_evidence: [],
          assertion_evidence: [],
          limitations: [],
          evidence_items: [],
        },
        {
          statement: "Reservation fails with a clear error when stock is insufficient.",
          classification: "implements",
          certainty: "high",
          explanation:
            "Diff evidence demonstrates the required behaviour (reserve inventory / create reservation, reject or fail when stock is insufficient).",
          source_kind: "acceptance_criterion",
          expected_behaviour: "Fail clearly when stock is insufficient",
          decision_explanation:
            "Diff evidence demonstrates the required behaviour (reserve inventory / create reservation, reject or fail when stock is insufficient).",
          supported_behaviours: [
            "reserve inventory / create reservation",
            "reject or fail when stock is insufficient",
          ],
          unsupported_behaviours: [],
          missing_behaviour: [],
          files: ["shopcore/inventory.py"],
          symbols: ["reserve", "ReservationError"],
          direct_evidence: [
            "Behaviour in shopcore/inventory.py: raise ReservationError(f\"insufficient stock for {line.sku}\")",
          ],
          indirect_evidence: [],
          missing_evidence: [],
          assertion_evidence: [],
          limitations: [],
          evidence_items: [],
        },
        {
          statement: "A successful reservation decrements available stock.",
          classification: "implements",
          certainty: "high",
          explanation:
            "Diff evidence demonstrates the required behaviour (reserve inventory / create reservation, decrement available stock on success).",
          source_kind: "acceptance_criterion",
          expected_behaviour: "Decrement available stock on successful reservation",
          decision_explanation:
            "Diff evidence demonstrates the required behaviour (reserve inventory / create reservation, decrement available stock on success).",
          supported_behaviours: [
            "reserve inventory / create reservation",
            "decrement available stock on success",
          ],
          unsupported_behaviours: [],
          missing_behaviour: [],
          files: ["shopcore/inventory.py"],
          symbols: ["reserve"],
          direct_evidence: [
            "Behaviour in shopcore/inventory.py: STOCK_LEVELS[line.sku] -= line.quantity",
          ],
          indirect_evidence: [],
          missing_evidence: [],
          assertion_evidence: [],
          limitations: [],
          evidence_items: [],
        },
      ],
    },
  },
  impact: {
    available: true,
    status: "complete",
    status_explanation:
      "Every changed file was analysed and dependency traversal finished without coverage gaps.",
    coverage_gaps: [],
    explanation: "Compared base 111111111111… to head 222222222222…: 1 added, 1 modified file(s).",
    edges: [
      {
        changed_path: "shopcore/checkout.py",
        relationship: "changed_component",
        impacted_path: "shopcore/checkout.py",
        explanation: "Component 'shopcore.checkout' changed between base and head.",
      },
      {
        changed_path: "shopcore/checkout.py",
        relationship: "changed_component",
        impacted_path: "shopcore/checkout.py",
        explanation: "Component 'checkout' changed between base and head.",
      },
      {
        changed_path: "shopcore/orders.py",
        relationship: "changed_component",
        impacted_path: "shopcore/orders.py",
        explanation: "Component 'Order' changed between base and head.",
      },
      {
        changed_path: "shopcore/checkout.py",
        relationship: "confirmed_call",
        impacted_path: "tests/test_checkout.py",
        explanation: "Direct impact via function_call (depth 1).",
      },
      {
        changed_path: "shopcore/checkout.py",
        relationship: "confirmed_call",
        impacted_path: "tests/test_checkout.py",
        explanation: "Duplicate edge from a second extractor.",
      },
    ],
    unresolved: [
      {
        label: "order_id",
        source_file_path: "shopcore/checkout.py",
        resolution_status: "unresolved",
        explanation:
          "Graph edge edge:2a5b2a5ea72f01d40dcd has no target node (unresolved); not traversed as a resolved dependency.",
      },
      {
        label: "order_id",
        source_file_path: "shopcore/orders.py",
        resolution_status: "unresolved",
        explanation:
          "Graph edge edge:6366fc1af858bebf0e94 has no target node (unresolved); not traversed as a resolved dependency.",
      },
    ],
    limitations: [],
  },
  risk: {
    available: true,
    level: "medium",
    score: 26.64,
    explanation:
      "Overall risk score 27/100 → medium (coverage 100%). Top contributors: change_complexity=60 (weighted 9.0); dependency_exposure=35 (weighted 7.0); historical_reliability=28 (weighted 5.6). Not a production failure probability.",
    coverage_ratio: 1.0,
    coverage_explanation: "Weighted evidence coverage 100% (required 70%); scored=6, unscored=0.",
    meets_minimum_coverage: true,
    unscored_dimensions: [],
    dimensions: [
      {
        dimension: "change_complexity",
        score: 60,
        scored: true,
        status: "partial",
        explanation: "Change complexity score 60/100.",
        reasons: ["1 module root(s) touched", "7 symbol add/mod/delete event(s)"],
      },
      {
        dimension: "dependency_exposure",
        score: 35,
        scored: true,
        status: "partial",
        explanation: "Dependency exposure score 35/100.",
        reasons: ["1 unique directly impacted path(s)", "Max impact depth 1"],
      },
      {
        dimension: "historical_reliability",
        score: 28,
        scored: true,
        status: "available",
        explanation: "Historical reliability score 28/100.",
        reasons: [],
      },
      {
        dimension: "ci_validation",
        score: 0,
        scored: true,
        status: "available",
        explanation: "CI validation score 0/100.",
        reasons: [],
      },
    ],
    limitations: [],
  },
  tests: [
    {
      recommendation_id: "testrec:64f1788bb34fb8b1",
      name: "test_checkout_reserves_inventory",
      priority: "Critical",
      reason:
        "Recommend test_checkout_reserves_inventory because it has direct calls_function evidence for checkout. Score 100 is the maximum approved evidence category. calls_function / direct: 100 points; 1 distinct evidence site(s) do not add further points Duplicate evidence and additional dependency paths are not summed. P0 Critical: direct high-confidence relationship to a changed production symbol Confidence is the minimum confidence of the governing evidence. Static relationship evidence does not prove behavioural coverage, test execution, or that this recommendation detects a defect.",
      related_files: ["shopcore/checkout.py"],
      executed: true,
      execution_label: "Executed (passed)",
      observed_result: "passed",
      traceability_status: "covered",
    },
    {
      recommendation_id: "testrec:a32bb05f9371dd07",
      name: "tests/test_checkout.py",
      priority: "High",
      reason:
        "Recommend tests/test_checkout.py because it has direct imports_symbol evidence for checkout; direct imports_module evidence for shopcore.checkout. Score 65 is the maximum approved evidence category. imports_symbol / direct: 65 points; 1 distinct evidence site(s) do not add further points imports_module / direct: 60 points; 1 distinct evidence site(s) do not add further points Duplicate evidence and additional dependency paths are not summed. P1 High: direct module or symbol relationship Confidence is the minimum confidence of the governing evidence.",
      related_files: ["shopcore/checkout.py"],
      executed: null,
      execution_label: "No execution evidence",
      observed_result: null,
      traceability_status: "no_execution_evidence",
    },
  ],
  validation: {
    available: true,
    explanation:
      "Validation evidence for github:repository:shopcore-checkout@2222222222222222222222222222222222222222: provider=available, checks=1.",
    checks: [
      {
        name: "checkout-tests",
        requirement: "required",
        execution_status: "executed",
        observed_result: "passed",
        identity_status: "matched",
        workflow_name: "CI",
        run_id: "20481100201",
        started_at: "2026-03-02T09:04:00Z",
        completed_at: "2026-03-02T09:07:17Z",
      },
    ],
    missing_evidence: [
      "Recommendation testrec:64f1788bb34fb8b1: no_execution_evidence",
      "A passing CI check does not prove that any recommended test ran",
    ],
    limitations: ["A passing CI check does not prove that any recommended test ran"],
  },
  readiness: {
    available: true,
    status: "conditionally_ready",
    summary: "conditionally_ready: blockers=0, missing_evidence=0, conditions=2",
    explanation:
      "Readiness for github:repository:shopcore-checkout#88 @222222222222: conditionally_ready: blockers=0.",
    blockers: [],
    conditions: [
      { title: "Test recommendation ranking is partial", detail: "Recommended tests were not executed." },
      {
        title: "Recommended P0 test test_checkout_reserves_inventory has no execution evidence",
        detail: "A recommendation is not considered executed without explicit evidence",
      },
    ],
    missing_evidence: [],
    rationale: ["No blockers and required evidence is present; 2 condition(s) remain"],
  },
  report_sections: [
    {
      section_id: "task",
      title: "Task understanding",
      present: true,
      evidence_accepted: true,
      summary: "Task understanding was assembled from available Team 2 fields.",
      facts: [{ name: "task_id", value: TASK_ID, items: [] }],
    },
    {
      section_id: "readiness",
      title: "Readiness",
      present: true,
      evidence_accepted: true,
      summary: "Stored report section.",
      facts: [{ name: "items", value: null, items: ["rd-cond:5a7bf0bb8c6b8e20:recommendations_partial"] }],
    },
  ],
  model_explanations: {
    available: true,
    provider: "nvidia",
    model: "nvidia/nemotron-3-ultra-550b-a55b",
    model_calls: 3,
    notice: "Model explanations do not change scope, impact, risk, readiness or the Module 12 report.",
    modules: [
      {
        module: "task_understanding",
        title: "Task understanding (Module 4)",
        status: "applied",
        model_calls: 1,
        items: [
          {
            kind: "objective",
            statement: "Reserve inventory during checkout",
            reference: `${TASK_ID}#title`,
          },
        ],
        limitations: [],
      },
      {
        module: "code_change",
        title: "Code change analysis (Module 5)",
        status: "applied",
        model_calls: 1,
        items: [
          {
            kind: "changed_functionality",
            statement: "shopcore/checkout.py adds reserve(order_id)",
            reference: "shopcore/checkout.py",
          },
        ],
        limitations: [],
      },
      {
        module: "scope",
        title: "Scope validation (Module 6)",
        status: "timeout",
        model_calls: 1,
        items: [],
        limitations: ["The scope explanation request timed out."],
      },
      {
        module: "test_recommendations",
        title: "Test recommendations (Module 9)",
        status: "applied",
        model_calls: 1,
        items: [
          {
            kind: "test_relevance",
            statement: "test_checkout_reserves_inventory calls checkout.",
            reference: "testrec:64f1788bb34fb8b1",
          },
        ],
        limitations: [],
      },
    ],
    error: null,
  },
});

const pr89 = pullRequest({
  pull_request_number: 89,
  title: "Checkout change without an explicit task reference",
  readiness_status: "insufficient_evidence",
});

const pr90 = pullRequest({
  pull_request_number: 90,
  title: "Checkout change with a failed required check",
  readiness_status: "not_ready",
  organization_id: "org-shopcore",
  organization_name: "Shopcore",
  team_id: "team-checkout",
  team_name: "Checkout Experience",
  project_id: "proj-commerce",
  project_name: "Shopcore commerce",
  employee_id: "emp-mina",
  employee_name: "Mina Assignee",
  risk_level: "medium",
  source_branch: "feature/checkout-reservation-events",
  head_revision: "7777777777777777777777777777777777777777",
  files_changed: 1,
  files: [
    { path: "shopcore/inventory.py", change_type: "modified", additions: 5, deletions: 1, summary: null },
  ],
  impact: {
    available: true,
    status: "partial",
    status_explanation: "Some dependencies could not be analysed, so the impact shown may be incomplete.",
    coverage_gaps: [
      {
        kind: "unresolved_internal_imports",
        label: "Unresolved internal import",
        items: ["shopcore.reservation_events"],
        source_paths: ["shopcore/inventory.py"],
        explanation:
          "shopcore/inventory.py imports shopcore.reservation_events, which could not be found in the analysed repository revision. Code that depends on it cannot be traced, so the impact shown may be incomplete.",
      },
    ],
    explanation: "Compared base to head.",
    edges: [],
    unresolved: [],
    limitations: ["Unresolved internal imports: shopcore.reservation_events"],
  },
  validation: {
    available: true,
    explanation: "checkout-tests failed.",
    checks: [
      {
        name: "checkout-tests",
        requirement: "required",
        execution_status: "executed",
        observed_result: "failed",
        identity_status: "matched",
      },
    ],
    missing_evidence: [],
    limitations: [],
  },
  readiness: {
    available: true,
    status: "not_ready",
    summary: "A required check failed.",
    explanation: "checkout-tests failed.",
    blockers: [{ title: "Required check failed", detail: "checkout-tests failed." }],
    conditions: [],
    missing_evidence: [],
    rationale: [],
  },
});

const pr91 = pullRequest({
  pull_request_number: 91,
  title: "Add payment gateway retries and normalise customer phone numbers",
  readiness_status: "not_ready",
  organization_id: "org-shopcore",
  organization_name: "Shopcore",
  team_id: "team-checkout",
  team_name: "Checkout Experience",
  project_id: "proj-commerce",
  project_name: "Shopcore commerce",
  employee_id: "emp-arjun",
  employee_name: "Arjun Engineer",
  task_id: "team2:task:marketplace-seller-inventory-reservation",
  task_title: "Reserve inventory for marketplace sellers",
  risk_level: "medium",
  scope: {
    within_scope: "out_of_scope",
    summary: "No analyzed file overlaps the linked task requirements.",
    out_of_scope_paths: ["shopcore/customers/profile.py", "shopcore/payments/gateway.py"],
    in_scope_paths: [],
    partially_related_paths: [],
    uncertain_paths: [],
    requirements_covered: [],
    requirements_not_covered: [],
    missing_evidence: [],
    other_tasks: [],
    declared_task_dependencies: [],
    task_requirements: [
      "Implement inventory reservation during checkout for marketplace sellers",
      "Checkout reserves seller inventory quantities.",
    ],
    files: [
      {
        path: "shopcore/customers/profile.py",
        classification: "out_of_scope",
        certainty: "medium",
        explanation: "No explicit requirement tokens overlap this file.",
        matched_requirements: [],
        unmatched_requirements: [
          "Implement inventory reservation during checkout for marketplace sellers",
          "Checkout reserves seller inventory quantities.",
        ],
        changed_symbols: [
          { name: "InvalidPhoneNumber", kind: "class", change: "added" },
          { name: "normalize_phone", kind: "function", change: "added" },
          { name: "update_phone", kind: "function", change: "modified" },
        ],
        commit_messages: [],
        uncertainty_reasons: [],
      },
      {
        path: "shopcore/payments/gateway.py",
        classification: "out_of_scope",
        certainty: "medium",
        explanation: "No explicit requirement tokens overlap this file.",
        matched_requirements: [],
        unmatched_requirements: [
          "Implement inventory reservation during checkout for marketplace sellers",
          "Checkout reserves seller inventory quantities.",
        ],
        changed_symbols: [{ name: "charge_card", kind: "function", change: "modified" }],
        commit_messages: ["Retry gateway timeouts; normalize phone numbers"],
        uncertainty_reasons: [],
      },
    ],
    semantic: {
      available: true,
      overall: "unsupported",
      scope_decision: { scope_verdict: "out_of_scope", confidence: "medium", fulfilment_summary: {}, limitations: [] },
      summary: "Evaluated functional requirements against changed-code behaviour.",
      in_scope_files: [],
      partially_in_scope_files: [],
      out_of_scope_files: [],
      limitations: [],
      requirements: [
        {
          statement: "Checkout reserves seller inventory quantities.",
          classification: "unrelated",
          certainty: "medium",
          explanation: "Available diffs and symbols do not evidence a relationship to this requirement.",
          source_kind: "acceptance_criterion",
          expected_behaviour: "Reserve seller inventory quantities at checkout",
          decision_explanation:
            "Available diffs and symbols do not evidence a relationship to this requirement.",
          supported_behaviours: [],
          unsupported_behaviours: ["marketplace seller inventory quantities"],
          missing_behaviour: ["marketplace seller inventory quantities"],
          files: [],
          symbols: [],
          direct_evidence: [],
          indirect_evidence: [],
          missing_evidence: [],
          assertion_evidence: [],
          limitations: [],
          evidence_items: [],
        },
      ],
    },
  },
  readiness: {
    available: true,
    status: "not_ready",
    summary: "The change is outside the linked task.",
    explanation: "Scope validation found the change out of scope.",
    blockers: [{ title: "Change is out of scope for the linked task", detail: "No changed file matches the task." }],
    conditions: [],
    missing_evidence: [],
    rationale: [],
  },
});

export const dashboard: PocDashboardResponse = {
  last_run_at: "2026-03-02T10:00:00Z",
  generated_at: "2026-03-02T09:30:00Z",
  data_source: "Shopcore mock source records (Team 1, Team 2, GitHub, CI, history) via AcceptancePipelineService",
  data_mode: "mock",
  source_provenance: {
    data_mode: "mock",
    team1: "mock",
    team2: "mock",
    github: "mock",
    github_live_ready: false,
    provider_world: "poc",
    hybrid_repository: null,
    summary: "Mock mode. Team 1, Team 2, and GitHub all use deterministic local fixtures.",
  },
  selection: {
    repository: "shopcore/checkout",
    pull_request_number: null,
    available_repositories: ["shopcore/checkout"],
    available_pull_request_numbers: [88, 89, 90, 91],
  },
  evidence_limitations: [
    "Team 1 (organisation / team / employee) uses deterministic mock fixtures.",
    "GitHub pull requests, repository snapshots, and Checks use Shopcore mock fixtures.",
  ],
  hierarchy_notes: ["The team shown is the Team 1 team of the task assignee."],
  pull_requests: [pr88, pr89, pr90, pr91],
};

export const hybridDashboard: PocDashboardResponse = {
  ...dashboard,
  data_mode: "hybrid",
  data_source:
    "Hybrid mode: mock Team 1 / Team 2 + live GitHub (PRs, snapshots, Checks; explicit PR→task mapping)",
  source_provenance: {
    data_mode: "hybrid",
    team1: "mock",
    team2: "mock",
    github: "live",
    github_live_ready: true,
    provider_world: "poc",
    hybrid_repository: "acme/checkout",
    summary: "Hybrid mode. Team 1 and Team 2 remain mock; GitHub uses live adapters.",
  },
  selection: {
    repository: "acme/checkout",
    pull_request_number: null,
    available_repositories: ["acme/checkout"],
    available_pull_request_numbers: [7, 8],
  },
  evidence_limitations: [
    "Team 1 (organisation / team / employee) remains mock-backed.",
    "GitHub pull requests, repository snapshots (Contents/Trees), and Checks are live.",
  ],
  pull_requests: [
    { ...pr88, pull_request_number: 7, id: "github:repository:acme/checkout:7", repository_name: "acme/checkout" },
    { ...pr89, pull_request_number: 8, id: "github:repository:acme/checkout:8", repository_name: "acme/checkout" },
  ],
};

function LocationProbe() {
  const location = useLocation();
  return <output data-testid="location">{`${location.pathname}${location.search}`}</output>;
}

export function renderAt(entry: string) {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route path="/change-intelligence" element={<ChangeIntelligencePage />} />
        <Route
          path="/change-intelligence/pull-requests/:prNumber"
          element={<PullRequestReportPage />}
        />
      </Routes>
      <LocationProbe />
    </MemoryRouter>,
  );
}
