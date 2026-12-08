import type {
  MappingCandidate,
  MappingRelationshipType,
  MappingReviewItem,
  MappingReviewStatus,
  MappingTargetEntityType,
  ReviewerIdentity,
} from "@/types/changeIntelligence";

export const RELATIONSHIP_TYPE_OPTIONS: { value: MappingRelationshipType; label: string }[] = [
  { value: "pull_request_task", label: "PR → Task" },
  { value: "pull_request_project", label: "PR → Project" },
  { value: "pull_request_repository", label: "PR → Repository" },
  { value: "commit_task", label: "Commit → Task" },
  { value: "employee_task_assignment", label: "Employee → Task" },
];

export const STATUS_OPTIONS: { value: MappingReviewStatus; label: string }[] = [
  { value: "pending_review", label: "Pending review" },
  { value: "conflict_requiring_review", label: "Conflict requiring review" },
  { value: "unresolved", label: "Unresolved" },
  { value: "confirmed_by_reviewer", label: "Confirmed by reviewer" },
  { value: "rejected_by_reviewer", label: "Rejected by reviewer" },
  { value: "confirmed_automatically", label: "Confirmed automatically" },
];

export const TARGET_TYPE_OPTIONS: { value: MappingTargetEntityType; label: string }[] = [
  { value: "task", label: "Task" },
  { value: "project", label: "Project" },
  { value: "repository", label: "Repository" },
  { value: "employee", label: "Employee" },
];

export const DEFAULT_DEV_REVIEWER: ReviewerIdentity = {
  reviewer_id: "dev:reviewer:local",
  display_name: "Local Development Reviewer",
  authenticity: "development_test",
};

const OPEN_STATUSES: MappingReviewStatus[] = [
  "pending_review",
  "conflict_requiring_review",
  "unresolved",
];

const REVIEWED_STATUSES: MappingReviewStatus[] = [
  "confirmed_by_reviewer",
  "rejected_by_reviewer",
];

export function statusLabel(status: MappingReviewStatus): string {
  return STATUS_OPTIONS.find((option) => option.value === status)?.label ?? status;
}

export function relationshipLabel(type: MappingRelationshipType): string {
  return RELATIONSHIP_TYPE_OPTIONS.find((option) => option.value === type)?.label ?? type;
}

export function statusTone(
  status: MappingReviewStatus,
  stale = false,
): "success" | "warning" | "danger" | "neutral" {
  if (stale) {
    return "warning";
  }
  switch (status) {
    case "confirmed_by_reviewer":
    case "confirmed_automatically":
      return "success";
    case "rejected_by_reviewer":
      return "danger";
    case "pending_review":
    case "conflict_requiring_review":
      return "warning";
    case "unresolved":
    default:
      return "neutral";
  }
}

export function formatDateTime(value: string | null | undefined): string {
  if (!value) {
    return "—";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return date.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/** Analysis timestamps include seconds so same-minute refreshes stay distinguishable. */
export function formatAnalysisDateTime(value: string | null | undefined): string {
  if (!value) {
    return "—";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return date.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function describeSourceEntity(item: MappingReviewItem): string {
  const subject = item.subject;
  const parts: string[] = [];
  if (subject.repository_id) {
    parts.push(subject.repository_id);
  }
  if (subject.pull_request_number != null) {
    parts.push(`PR #${subject.pull_request_number}`);
  }
  if (subject.commit_sha) {
    parts.push(`commit ${subject.commit_sha.slice(0, 8)}`);
  }
  if (subject.task_id && item.relationship_type === "employee_task_assignment") {
    parts.push(subject.task_id);
  }
  if (subject.employee_id && item.relationship_type === "employee_task_assignment") {
    parts.push(`employee ${subject.employee_id}`);
  }
  return parts.join(" · ") || item.mapping_id;
}

export function proposedTarget(item: MappingReviewItem): {
  type: MappingTargetEntityType | null;
  id: string | null;
  label: string;
} {
  if (item.current_override?.target_entity_id) {
    return {
      type: item.current_override.target_entity_type,
      id: item.current_override.target_entity_id,
      label: `${item.current_override.target_entity_type}: ${item.current_override.target_entity_id}`,
    };
  }
  const original = item.original_association;
  if (original.task_id) {
    return { type: "task", id: original.task_id, label: `task: ${original.task_id}` };
  }
  if (original.project_id) {
    return { type: "project", id: original.project_id, label: `project: ${original.project_id}` };
  }
  if (original.repository_id) {
    return {
      type: "repository",
      id: original.repository_id,
      label: `repository: ${original.repository_id}`,
    };
  }
  if (original.employee_id) {
    return {
      type: "employee",
      id: original.employee_id,
      label: `employee: ${original.employee_id}`,
    };
  }
  if (item.candidates.length === 1 && item.candidates[0].target_entity_id) {
    const candidate = item.candidates[0];
    return {
      type: candidate.target_entity_type,
      id: candidate.target_entity_id,
      label: `${candidate.target_entity_type}: ${candidate.target_entity_id}`,
    };
  }
  if (item.candidates.length > 1) {
    return {
      type: null,
      id: null,
      label: `${item.candidates.length} candidates`,
    };
  }
  return { type: null, id: null, label: "No target proposed" };
}

export function provenanceLabel(item: MappingReviewItem): string {
  if (item.current_override) {
    return "Reviewer decision";
  }
  if (item.automatic_confirmed || item.status === "confirmed_automatically") {
    return "Automatic";
  }
  return "Awaiting review";
}

export function canConfirm(item: MappingReviewItem): boolean {
  return OPEN_STATUSES.includes(item.status) && item.candidates.some((c) => c.target_entity_id);
}

export function canReject(item: MappingReviewItem): boolean {
  return OPEN_STATUSES.includes(item.status);
}

export function canCorrect(item: MappingReviewItem): boolean {
  return OPEN_STATUSES.includes(item.status) || REVIEWED_STATUSES.includes(item.status);
}

export function canReopen(item: MappingReviewItem): boolean {
  return REVIEWED_STATUSES.includes(item.status);
}

export function confirmableCandidates(item: MappingReviewItem): MappingCandidate[] {
  return item.candidates.filter((candidate) => Boolean(candidate.target_entity_id));
}

export function matchesTextQuery(item: MappingReviewItem, query: string): boolean {
  const normalized = query.trim().toLowerCase();
  if (!normalized) {
    return true;
  }
  const haystack = [
    item.mapping_id,
    item.relationship_type,
    item.status,
    item.subject.repository_id,
    item.subject.pull_request_id,
    item.subject.project_id,
    item.subject.task_id,
    item.subject.employee_id,
    item.subject.commit_sha,
    item.original_association.task_id,
    item.original_association.project_id,
    item.original_association.repository_id,
    item.original_association.employee_id,
    item.current_override?.target_entity_id,
  ]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();
  return haystack.includes(normalized);
}

export interface MappingStatusCounts {
  total: number;
  pending_review: number;
  conflict_requiring_review: number;
  unresolved: number;
  confirmed_by_reviewer: number;
  rejected_by_reviewer: number;
  confirmed_automatically: number;
  stale: number;
}

export function countStatuses(items: MappingReviewItem[]): MappingStatusCounts {
  const counts: MappingStatusCounts = {
    total: items.length,
    pending_review: 0,
    conflict_requiring_review: 0,
    unresolved: 0,
    confirmed_by_reviewer: 0,
    rejected_by_reviewer: 0,
    confirmed_automatically: 0,
    stale: 0,
  };
  for (const item of items) {
    counts[item.status] += 1;
    if (item.source_changed_since_review) {
      counts.stale += 1;
    }
  }
  return counts;
}

export function createIdempotencyKey(action: string): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return `${action}:${crypto.randomUUID()}`;
  }
  return `${action}:${Date.now()}:${Math.random().toString(16).slice(2)}`;
}
