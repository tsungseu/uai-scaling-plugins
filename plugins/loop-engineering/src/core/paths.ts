import type { Stats } from "node:fs";
import { lstat, readlink, realpath } from "node:fs/promises";
import { basename, dirname, isAbsolute, join, relative, resolve } from "node:path";
import { LoopError, type LoopId } from "../contracts/domain.js";
import { captureProcess, trustedGitExecutable } from "./trusted-git.js";

const LOOP_ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$/;
const GIT_REPOSITORY_ENVIRONMENT_KEYS = new Set([
  "GIT_DIR",
  "GIT_WORK_TREE",
  "GIT_IMPLICIT_WORK_TREE",
  "GIT_COMMON_DIR",
  "GIT_INDEX_FILE",
  "GIT_OBJECT_DIRECTORY",
  "GIT_ALTERNATE_OBJECT_DIRECTORIES",
  "GIT_CONFIG",
  "GIT_CONFIG_PARAMETERS",
  "GIT_CONFIG_COUNT",
  "GIT_CEILING_DIRECTORIES",
  "GIT_DISCOVERY_ACROSS_FILESYSTEM",
  "GIT_GRAFT_FILE",
  "GIT_NO_REPLACE_OBJECTS",
  "GIT_REPLACE_REF_BASE",
  "GIT_NAMESPACE",
  "GIT_PREFIX",
  "GIT_QUARANTINE_PATH",
  "GIT_SHALLOW_FILE",
  "GIT_SUPER_PREFIX",
  "GIT_INTERNAL_SUPER_PREFIX",
]);

export interface WorkspaceLayout {
  workspaceRoot: string;
  stateRoot: string;
  projectPolicyJson: string;
  preferencesJson: string;
  loopsRoot: string;
  releasesRoot: string;
  knowledgeProposalsRoot: string;
  localCoordinationRoot: string;
}

export interface LoopLayout extends WorkspaceLayout {
  loopId: LoopId;
  loopRoot: string;
  loopJson: string;
  eventsJsonl: string;
  loopMarkdown: string;
  harnessRoot: string;
  evidenceRoot: string;
  checkpointsRoot: string;
  handoffJson: string;
}

export function parseLoopId(value: string): LoopId {
  if (!LOOP_ID_PATTERN.test(value)) {
    throw new LoopError("INVALID_LOOP_ID", "Loop ID must be 1-96 ASCII letters, numbers, dots, underscores, or hyphens and start with a letter or number.", { value });
  }
  return value as LoopId;
}

export function resolveLayout(workspace: string): WorkspaceLayout;
export function resolveLayout(workspace: string, loopId: LoopId): LoopLayout;
export function resolveLayout(workspace: string, loopId?: LoopId): WorkspaceLayout | LoopLayout {
  const workspaceRoot = resolve(workspace);
  const stateRoot = join(workspaceRoot, ".ai-loop");
  const workspaceLayout: WorkspaceLayout = {
    workspaceRoot,
    stateRoot,
    projectPolicyJson: join(stateRoot, "project-policy.json"),
    preferencesJson: join(stateRoot, "preferences.json"),
    loopsRoot: join(stateRoot, "loop"),
    releasesRoot: join(stateRoot, "releases"),
    knowledgeProposalsRoot: join(stateRoot, "knowledge", "proposals"),
    localCoordinationRoot: join(stateRoot, "coordination"),
  };

  if (loopId === undefined) return workspaceLayout;

  const loopRoot = join(workspaceLayout.loopsRoot, loopId);
  return {
    ...workspaceLayout,
    loopId,
    loopRoot,
    loopJson: join(loopRoot, "LOOP.json"),
    eventsJsonl: join(loopRoot, "events.jsonl"),
    loopMarkdown: join(loopRoot, "LOOP.md"),
    harnessRoot: join(loopRoot, "harness"),
    evidenceRoot: join(loopRoot, "evidence"),
    checkpointsRoot: join(loopRoot, "checkpoints"),
    handoffJson: join(loopRoot, "handoff.json"),
  };
}

function comparablePath(path: string): string {
  return process.platform === "win32" ? path.toLowerCase() : path;
}

async function resolveThroughExistingParent(path: string, hops = 0): Promise<string> {
  if (hops > 40) throw new Error(`Too many symbolic links while resolving: ${path}`);
  let current = path;
  const missingSegments: string[] = [];

  for (;;) {
    try {
      const existing = await realpath(current);
      return resolve(existing, ...missingSegments.reverse());
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
      let linkStat: Stats | null = null;
      try {
        linkStat = await lstat(current);
      } catch (lstatError) {
        if ((lstatError as NodeJS.ErrnoException).code !== "ENOENT") throw lstatError;
      }
      if (linkStat?.isSymbolicLink()) {
        const target = await readlink(current);
        const next = resolve(dirname(current), target, ...missingSegments.reverse());
        return resolveThroughExistingParent(next, hops + 1);
      }
      const parent = dirname(current);
      if (parent === current) throw error;
      missingSegments.push(basename(current));
      current = parent;
    }
  }
}

export async function assertContained(root: string, candidate: string): Promise<string> {
  const canonicalRoot = await realpath(resolve(root));
  const absoluteCandidate = isAbsolute(candidate) ? resolve(candidate) : resolve(canonicalRoot, candidate);
  const canonicalCandidate = await resolveThroughExistingParent(absoluteCandidate);
  const containment = relative(comparablePath(canonicalRoot), comparablePath(canonicalCandidate));

  if (containment === ".." || containment.startsWith(`..${process.platform === "win32" ? "\\" : "/"}`) || isAbsolute(containment)) {
    throw new Error(`Candidate path is outside the canonical root: ${candidate}`);
  }
  return canonicalCandidate;
}

/** Dedicated artifact stores may not alias Loop/evidence paths, even inside the workspace. */
export async function assertDedicatedPath(workspace: string, candidate: string): Promise<void> {
  const resolvedWorkspace = resolve(workspace);
  const canonicalWorkspace = await realpath(resolvedWorkspace);
  await assertContained(workspace, candidate);
  const resolvedCandidate = isAbsolute(candidate) ? resolve(candidate) : resolve(resolvedWorkspace, candidate);
  const sep = process.platform === "win32" ? "\\" : "/";
  const isOutside = (value: string): boolean => value === ".." || value.startsWith(`..${sep}`) || isAbsolute(value);
  let rel = relative(comparablePath(resolvedWorkspace), comparablePath(resolvedCandidate));
  let walkRel = relative(resolvedWorkspace, resolvedCandidate);
  if (isOutside(rel)) {
    rel = relative(comparablePath(canonicalWorkspace), comparablePath(resolvedCandidate));
    walkRel = relative(canonicalWorkspace, resolvedCandidate);
    if (isOutside(rel)) {
      throw new LoopError("SCHEMA_INVALID", "Artifact path is outside the workspace.");
    }
  }
  if (rel === "") return;
  let current = canonicalWorkspace;
  for (const component of walkRel.split(/[\\/]/u)) {
    if (component === "" || component === ".") continue;
    current = join(current, component);
    try {
      if ((await lstat(current)).isSymbolicLink()) throw new LoopError("SCHEMA_INVALID", "Dedicated artifact paths cannot contain symbolic links.");
    } catch (error) { if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error; }
  }
}

type GitProbeResult =
  | { kind: "FOUND"; path: string }
  | { kind: "NOT_REPOSITORY" }
  | { kind: "FAILED"; details: Readonly<Record<string, unknown>> };

interface GitProbeEnvironment {
  env: NodeJS.ProcessEnv;
  pollutedKeys: readonly string[];
}

function gitProbeEnvironment(): GitProbeEnvironment {
  const env: NodeJS.ProcessEnv = {};
  const pollutedKeys: string[] = [];
  for (const [key, value] of Object.entries(process.env)) {
    const normalizedKey = key.toUpperCase();
    if (GIT_REPOSITORY_ENVIRONMENT_KEYS.has(normalizedKey)) {
      if (value !== undefined && value !== "") pollutedKeys.push(normalizedKey);
      continue;
    }
    if (normalizedKey !== "LANG" && normalizedKey !== "LC_ALL" && normalizedKey !== "LANGUAGE") env[key] = value;
  }
  env.LANG = "C";
  env.LC_ALL = "C";
  return { env, pollutedKeys: [...new Set(pollutedKeys)].sort() };
}

async function gitCommonDirectory(workspace: string, environment: NodeJS.ProcessEnv): Promise<GitProbeResult> {
  if ((environment.PATH ?? "") === "" && process.env.PAI_LOOP_GIT_PATH === undefined) {
    return {
      kind: "FAILED",
      details: { cause: "PATH is empty; Git cannot be resolved.", error_code: "ENOENT" },
    };
  }
  let executable: string;
  try {
    executable = await trustedGitExecutable(workspace);
  } catch (error) {
    return {
      kind: "FAILED",
      details: { cause: error instanceof Error ? error.message : String(error), error_code: (error as NodeJS.ErrnoException).code ?? "UNKNOWN" },
    };
  }
  try {
    const result = await captureProcess(
      executable,
      ["--no-optional-locks", "-C", workspace, "rev-parse", "--path-format=absolute", "--git-common-dir"],
      {
        env: environment,
        timeoutMs: 10_000,
        maxStdoutBytes: 1024 * 1024,
        maxStderrBytes: 1024 * 1024,
      },
    );
    if (result.timedOut) {
      return { kind: "FAILED", details: { cause: "Git common-dir probe timed out.", exit_code: result.code } };
    }
    const stderr = result.stderr.toString("utf8").replace(/[\r\n]+$/u, "");
    if (result.code !== 0) {
      if (/\bnot a git repository\b/iu.test(stderr)) {
        return { kind: "NOT_REPOSITORY" };
      }
      return { kind: "FAILED", details: { exit_code: result.code, stderr } };
    }
    const output = result.stdout.toString("utf8").replace(/[\r\n]+$/u, "");
    return output === ""
      ? { kind: "FAILED", details: { exit_code: result.code, stderr, cause: "Git returned an empty common directory." } }
      : { kind: "FOUND", path: output };
  } catch (error) {
    return {
      kind: "FAILED",
      details: { cause: error instanceof Error ? error.message : String(error), error_code: (error as NodeJS.ErrnoException).code ?? "UNKNOWN" },
    };
  }
}

async function hasGitMarker(workspace: string): Promise<boolean> {
  let current = workspace;
  for (;;) {
    try {
      await lstat(join(current, ".git"));
      return true;
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
    }
    const parent = dirname(current);
    if (parent === current) return false;
    current = parent;
  }
}

function gitResolutionError(workspace: string, details: Readonly<Record<string, unknown>>): LoopError {
  return new LoopError("RECONCILE_REQUIRED", "Git repository identity could not be resolved safely.", {
    workspace,
    ...details,
  });
}

export async function resolveCoordinationRoot(workspace: string): Promise<string> {
  const environment = gitProbeEnvironment();
  if (environment.pollutedKeys.length > 0) {
    throw gitResolutionError(resolve(workspace), {
      cause: "Ambient Git repository selection is not allowed for coordination discovery.",
      environment_keys: environment.pollutedKeys,
    });
  }
  const canonicalWorkspace = await realpath(resolve(workspace));
  const probe = await gitCommonDirectory(canonicalWorkspace, environment.env);
  if (probe.kind === "FAILED") throw gitResolutionError(canonicalWorkspace, probe.details);
  if (probe.kind === "NOT_REPOSITORY") {
    try {
      if (!await hasGitMarker(canonicalWorkspace)) {
        return join(canonicalWorkspace, ".ai-loop", "coordination");
      }
    } catch (error) {
      throw gitResolutionError(canonicalWorkspace, {
        cause: error instanceof Error ? error.message : String(error),
      });
    }
    throw gitResolutionError(canonicalWorkspace, { cause: "A Git marker exists but Git rejected the repository." });
  }
  try {
    const canonicalCommonDirectory = await realpath(resolve(canonicalWorkspace, probe.path));
    return join(canonicalCommonDirectory, "pai-loop-engineering", "coordination");
  } catch (error) {
    throw gitResolutionError(canonicalWorkspace, {
      common_directory: probe.path,
      cause: error instanceof Error ? error.message : String(error),
    });
  }
}
