/**
 * The shapes this interface reads.
 *
 * Hand-written rather than imported from the generated OpenAPI types, and
 * deliberately narrow: these are the fields the pages actually use, so a change
 * to one of them breaks a build rather than a page at run time. The generated
 * types in `@plimsoll/contracts` remain the contract of record.
 */

export type RunStatus =
  | "QUEUED"
  | "ALLOCATING"
  | "STARTING"
  | "RUNNING"
  | "STOPPING"
  | "COMPLETED"
  | "FAILED"
  | "CANCELLED";

export const TERMINAL: ReadonlySet<RunStatus> = new Set<RunStatus>([
  "COMPLETED",
  "FAILED",
  "CANCELLED",
]);

export interface Page<T> {
  items: T[];
  nextCursor?: string | null;
}

export interface Project {
  id: string;
  name: string;
  projectKey: string;
  status: string;
  /** MEMBERS: its members, and the organisation's administrators. */
  access: "ORGANIZATION" | "MEMBERS";
  /** What whoever asks may do in it. The server decides again when they do it. */
  permissions: Permission[];
}

export interface SlaRule {
  name: string;
  metric: string;
  /** A transaction's name, or null for the whole run. */
  entity: string | null;
  operator: string;
  threshold: number;
  unit: string | null;
  severity: "ERROR" | "WARNING";
  enabled: boolean;
}

export interface TestPlan {
  scriptRepoId: string;
  /** Null follows the repository's default branch. */
  pinnedRef: string | null;
  virtualUsers: number;
  executionOrder: number;
}

/** Somewhere results are sent, besides here. */
export interface Destination {
  id: string;
  name: string;
  kind: "influxdb";
  url: string;
  hasToken: boolean;
  lastSentAt: string | null;
  /** Why the last attempt failed, or null if it worked. */
  lastError: string | null;
  createdAt: string;
}

export interface Channel {
  id: string;
  name: string;
  kind: "slack" | "teams" | "email";
  /** Enough to know it by. A webhook's address is a key to it, and is not shown. */
  shown: string;
  projectId: string | null;
  tell: "PROBLEMS" | "EVERYTHING";
  lastSentAt: string | null;
  lastError: string | null;
  createdAt: string;
}

/** So many new users a second, for so long. */
export interface ArrivalStage {
  seconds: number;
  perSecond: number;
  /** Climbs or falls to its rate over the whole stage. */
  ramped: boolean;
}

export interface PerformanceTest {
  id: string;
  projectId: string;
  name: string;
  configuration: {
    virtualUsers: number;
    durationSeconds: number;
    rampUpSeconds: number;
    generatorPoolId: string;
    maxCapacityLossPercent: number;
    /** Null is off. */
    stopOnErrorsPercent: number | null;
    stopOnErrorsSeconds: number;
    /** Whether whoever starts a run may name the commit of the plan. */
    allowRunRef: boolean;
    /** Load as a rate. Then virtualUsers is the most who may be there at once. */
    arrivals: ArrivalStage[] | null;
  };
  plans: TestPlan[];
  slaRules: SlaRule[];
  /** Sent back with an edit, which is refused if somebody else saved first. */
  version: number;
}

export interface Schedule {
  id: string;
  testId: string;
  /** Null when it is for one moment only, which `at` is. */
  cron: string | null;
  at: string | null;
  timezone: string;
  enabled: boolean;
  /** The next few. The first may have passed, while it is being tried again. */
  upcoming: string[];
  runsAs: string;
  lastRunId: string | null;
  /** Why the last one did not start, or null if it did. */
  lastError: string | null;
  lastErrorAt: string | null;
}

export interface GeneratorView {
  ordinal: number;
  status: string;
  assignedUsers: number;
  detail: string | null;
  lastHeartbeat: string | null;
  /** Added to every time it measured. Null until it has finished. */
  clockCorrectionSeconds?: number | null;
}

export interface RunStatusResponse {
  id: string;
  status: RunStatus;
  degraded: boolean;
  startedAt: string | null;
  endedAt: string | null;
  generators: GeneratorView[];
}

export interface PinnedRule {
  metric: string;
  entity: string | null;
  operator: string;
  threshold: number;
  unit?: string | null;
  enabled?: boolean;
}

export interface SlaRuleOutcome {
  name: string;
  metric: string;
  entity: string | null;
  operator: string;
  threshold: number;
  unit?: string | null;
  actual: number | null;
  verdict: "PASS" | "WARNING" | "FAIL" | "SKIPPED";
  detail: string;
  /** Judged over the whole run, though the rest was not. */
  wholeRun?: boolean;
}

export interface Run {
  id: string;
  projectId: string;
  performanceTestId: string;
  /** In a list only. */
  testName: string | null;
  projectName: string | null;
  runNumber: number;
  status: RunStatus;
  degraded: boolean;
  /** One user, once through the plan. */
  check: boolean;
  startedAt: string | null;
  endedAt: string | null;
  createdAt: string;
  slaResult: string | null;
  summary: {
    /** Why it failed, when it did. */
    reason?: string;
    generators?: number;
    sla?: { detail: string; rules: SlaRuleOutcome[] };
  } | null;
  configurationSnapshot: {
    bundleSha256?: string;
    /** As they were when it started. */
    slaRules?: PinnedRule[];
    plans?: { commitSha: string; advice?: Advice[] }[];
  };
}

/** Something that makes a plan measure less than it seems to. */
export interface Advice {
  code: string;
  message: string;
}

/** Whether a test can run, and what it would measure badly. */
export interface Preflight {
  ok: boolean;
  checks: { code: string; status: "PASS" | "FAIL" | "SKIPPED"; detail: string }[];
  advice: Advice[];
}

export interface CheckStep {
  name: string;
  ok: boolean;
  code: string;
  message: string;
  elapsedMs: number;
  method: string;
  url: string;
  requestHeaders: string;
  requestBody: string;
  responseHeaders: string;
  responseBody: string;
  cut: boolean;
  problems: { name: string; message: string }[];
}

export interface CheckReport {
  steps: CheckStep[];
  total: number;
  failed: number;
  finished: boolean;
  log: string[];
}

export interface TransactionSummary {
  transaction: string;
  count: number;
  errorCount: number;
  errorRate: number;
  min: number;
  max: number;
  mean: number;
  p50: number;
  p90: number;
  p95: number;
  p99: number;
  throughput: number;
  /** A group of requests timed together, not a request. */
  controller: boolean;
}

/** What was measured once every user had been started. */
export interface SteadyPart {
  beganAt: string;
  leftOutSeconds: number;
  transactions: TransactionSummary[];
  overall: TransactionSummary;
  /** False when it is too little to judge by, and limits use the whole run. */
  judged?: boolean;
}

export interface RunMetrics {
  runId: string;
  totalSamples: number;
  totalErrors: number;
  transactions: TransactionSummary[];
  overall: TransactionSummary | null;
  /** What limits and baselines use. Null when there is no such part. */
  steady?: SteadyPart | null;
}

/** One stretch of a run. Null is "nothing came back", which is not nought. */
export interface TimelinePoint {
  at: string;
  requests: number;
  errors: number;
  errorRate: number | null;
  throughput: number;
  p50: number | null;
  p95: number | null;
  p99: number | null;
  users: number | null;
}

export interface RunTimeline {
  stepSeconds: number;
  transaction: string | null;
  transactions: string[];
  points: TimelinePoint[];
}

export interface Baseline {
  runId: string;
  runNumber: number;
  tolerancePercent: number;
  /** Whether a run that is worse fails. */
  gate: boolean;
  createdAt: string;
}

export type Change = "BETTER" | "SAME" | "WORSE" | "TOO_FEW" | "NOT_JUDGED";

export interface ComparedMetric {
  metric: string;
  baseline: number;
  current: number;
  /** A ratio, or null when there was nothing to begin with. */
  change: number | null;
  verdict: Change;
}

export interface ComparedTransaction {
  transaction: string;
  controller: boolean;
  metrics: ComparedMetric[];
}

export interface RunComparison {
  runNumber: number;
  baselineRunId: string;
  baselineRunNumber: number;
  tolerancePercent: number;
  /** Both measured with all their users running. */
  steady?: boolean;
  verdict: Change;
  overall: ComparedTransaction | null;
  transactions: ComparedTransaction[];
  added: string[];
  reasons: string[];
  warnings: string[];
}

export interface ErrorGroup {
  fingerprint: string;
  errorCode: string | null;
  message: string | null;
  transaction: string | null;
  count: number;
  firstSeen: string;
  lastSeen: string;
  sample: string | null;
}

export interface RunErrors {
  runId: string;
  total: number;
  items: ErrorGroup[];
}

export interface Artifact {
  key: string;
  name: string;
  size: number;
  generator: number;
  lastModified: string;
}

/** A live window, as the socket publishes it. Every field arrives as text. */
export interface MetricEvent {
  type: "metric";
  runId: string;
  transaction: string;
  windowStart: string;
  count: string;
  errorCount: string;
  p50: string;
  p95: string;
  p99: string;
}

export interface StatusEvent {
  type: "run.status";
  runId: string;
  status: RunStatus;
}

export type LiveEvent = MetricEvent | StatusEvent;

export interface ScriptRepo {
  id: string;
  name: string;
  repoUrl: string;
  planPath: string;
  defaultRef: string;
  status: string;
  /** The token that results are reported to GitHub with. */
  verdictCredentialId: string | null;
  verdictError: string | null;
  verdictSentAt: string | null;
}

export interface GeneratorPool {
  id: string;
  name: string;
  runtime: string;
  maxGenerators: number;
  maxVusPerGenerator: number;
  capacity: number;
}

export interface VerifyFinding {
  code: string;
  severity: string;
  message: string;
}

export interface VerifyReport {
  ok: boolean;
  findings: VerifyFinding[];
}

export type OrgRole =
  "ORG_ADMIN" | "PERFORMANCE_ENGINEER" | "TESTER" | "VIEWER" | "GUEST";

export type ProjectRole = "PROJECT_ADMIN" | "PERFORMANCE_ENGINEER" | "TESTER" | "VIEWER";

export type Permission =
  | "project.read"
  | "project.write"
  | "project.admin"
  | "script.read"
  | "script.write"
  | "test.read"
  | "test.write"
  | "test.execute"
  | "admin.system";

export interface Member {
  userId: string;
  name: string;
  email: string;
  /** The highest of what was given by hand and what their groups give. */
  role: string;
  /** Null for somebody who is here only by a group, which is not changed here. */
  givenRole: string | null;
  groups: string[];
  status: "ACTIVE" | "SUSPENDED";
  createdAt: string;
}

/** Whether a project is open, and what closing it does. */
export interface AccessChange {
  access: Project["access"];
  /** How many see it only because it is open, and the first of their names. */
  loses: number;
  losesNames: string[];
  schedulesStop: string[];
  goesOn: {
    kind: "API_KEY" | "WEBHOOK" | "NOTIFICATION" | "DESTINATION" | "GITHUB";
    /** Null for a guest, who is not told what else there is. */
    name: string | null;
  }[];
  sharedSecrets: string[];
}

export interface User {
  id: string;
  email: string;
  name: string;
  /** The highest of what was given by hand and what their groups give. */
  orgRole: OrgRole;
  /** Null for somebody who only signed in: nobody chose a role for them. */
  givenRole: OrgRole | null;
  groups: string[];
  /** When a sign-in last said which groups they are in. */
  groupsSeenAt: string | null;
  /** When somebody came with this address whom the provider says is not them. */
  otherAt: string | null;
  status: "ACTIVE" | "SUSPENDED";
  signsInWith: SignsInWith;
  createdAt: string;
}

export interface UserInvited extends User {
  /** Returned once, when it is made. There is no endpoint that shows it again. */
  temporaryPassword: string;
}

export interface Me {
  id: string;
  email: string;
  name: string;
  orgRole: OrgRole;
  organizationId: string;
  signsInWith: SignsInWith;
}

/** PROVIDER is for whom the identity provider is the only way in. */
export type SignsInWith = "PASSWORD" | "PROVIDER";

export interface Credential {
  id: string;
  name: string;
  kind: "GIT_TOKEN" | "GIT_SSH_KEY" | "VARIABLE";
  /** The one project that may use it. Null is every project. */
  projectId: string | null;
  /** Fingerprints of the Git host of an SSH key. Null when it is not known yet. */
  hostKeys: string[] | null;
  createdAt: string;
}

export interface TargetPolicy {
  version: number;
  allowlist: string[];
  allowedElements: string[];
  /** For the whole organisation. Null is no limit. */
  maxVirtualUsers: number | null;
  maxDurationSeconds: number | null;
  /** Whether a project that was given no targets has none. */
  projectsNeedTargets: boolean;
}

export interface ProjectLimits {
  /** Null is every target the organisation permits, and an empty list is none. */
  targets: string[] | null;
  maxVirtualUsers: number | null;
  maxDurationSeconds: number | null;
  /** What is left when the project and the organisation have both had their say. */
  effectiveTargets: string[];
  virtualUsersInUse: number;
}

export interface ApiKey {
  id: string;
  name: string;
  /** The start of the key: enough to recognise it, too little to use. */
  prefix: string;
  scopes: string[];
  /** The only projects it reaches. Null is every project. */
  projectIds: string[] | null;
  lastUsedAt: string | null;
  expiresAt: string | null;
  createdAt: string;
  /** The server's decision, and the one the command goes by as well. */
  expiringSoon: boolean;
  /** Null when it was not written down. A key outlasts whoever made it. */
  createdBy: { id: string; name: string; active: boolean } | null;
}

export interface ApiKeyCreated extends Omit<ApiKey, "createdBy"> {
  /** Returned once, at creation. There is no endpoint that shows it again. */
  secret: string;
}

/** A group of the identity provider, and its role in a project or in the organisation. */
export interface GroupRole {
  id: string;
  /** Exactly as the provider sends it. */
  group: string;
  name: string | null;
  role: string;
  /** Who is in it by a sign-in of the last thirty days. */
  people: number;
  createdAt: string;
}

export interface OwnGroups {
  singleSignOn: boolean;
  /** Null when there was no sign-in through the provider in the last hour. */
  groups: string[] | null;
  leftOut: boolean;
}

/** What it would do to turn single sign-on off. */
export interface TurningOff {
  shutOut: number;
  shutOutNames: string[];
  rolesEnd: number;
  rolesEndNames: string[];
  administratorLeft: boolean;
}

export interface OrganizationSettings {
  newProjects: Project["access"];
  /** What somebody is whom neither a person nor a group gave a role. */
  signInRole: "VIEWER" | "GUEST";
  /** After how many hours whoever came by single sign-on has to do so again. */
  signInHours: number;
}
