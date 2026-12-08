import { spawn } from "node:child_process";
import { mkdtemp, realpath, stat } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, isAbsolute, join, relative, resolve, sep } from "node:path";
import { LoopError } from "../contracts/domain.js";

export interface CommandCapture {
  stdout: Buffer;
  stderr: Buffer;
  code: number | null;
  signal: NodeJS.Signals | null;
  timedOut?: boolean;
}

export interface CaptureOptions {
  cwd?: string | undefined;
  env?: NodeJS.ProcessEnv | undefined;
  maxStdoutBytes?: number | undefined;
  maxStderrBytes?: number | undefined;
  timeoutMs?: number | undefined;
}

export const DEFAULT_CAPTURE_LIMIT_BYTES = 64 * 1024 * 1024;

function schemaError(message: string, details: Readonly<Record<string, unknown>> = {}): LoopError {
  return new LoopError("SCHEMA_INVALID", message, details);
}

export function comparablePath(path: string): string {
  return process.platform === "win32" ? path.toLowerCase() : path;
}

export function nullDevice(): string {
  return process.platform === "win32" ? "NUL" : "/dev/null";
}

let emptyHooksDirectoryPromise: Promise<string> | undefined;

export async function emptyHooksDirectory(): Promise<string> {
  if (emptyHooksDirectoryPromise === undefined) {
    emptyHooksDirectoryPromise = mkdtemp(join(tmpdir(), "pai-git-hooks-"));
  }
  return emptyHooksDirectoryPromise;
}

export function gitEnvironment(executable: string): NodeJS.ProcessEnv {
  const environment: NodeJS.ProcessEnv = {
    LANG: "C",
    LC_ALL: "C",
    GIT_CONFIG_NOSYSTEM: "1",
    GIT_CONFIG_GLOBAL: nullDevice(),
    GIT_CONFIG_SYSTEM: nullDevice(),
    GIT_OPTIONAL_LOCKS: "0",
    GIT_PAGER: "cat",
    GIT_TERMINAL_PROMPT: "0",
  };
  for (const key of ["SystemRoot", "WINDIR", "TEMP", "TMP", "ComSpec", "PATHEXT"]) {
    if (process.env[key] !== undefined) environment[key] = process.env[key];
  }
  const gitBin = dirname(executable);
  const gitRoot = dirname(dirname(gitBin));
  const pathParts = [gitBin, join(gitRoot, "cmd"), join(gitRoot, "usr", "bin"), join(gitRoot, "mingw64", "bin")]
    .filter((part, index, values) => values.indexOf(part) === index);
  environment.PATH = pathParts.join(process.platform === "win32" ? ";" : ":");
  return environment;
}

export function captureProcess(command: string, args: readonly string[], options: CaptureOptions = {}): Promise<CommandCapture> {
  return new Promise((resolvePromise, rejectPromise) => {
    const child = spawn(command, args, {
      cwd: options.cwd,
      env: options.env,
      shell: false,
      windowsHide: true,
      stdio: ["ignore", "pipe", "pipe"],
    });
    const stdout: Buffer[] = [];
    const stderr: Buffer[] = [];
    let stdoutBytes = 0;
    let stderrBytes = 0;
    let overflow: "stdout" | "stderr" | undefined;
    let timedOut = false;
    const killChild = (): void => {
      try {
        child.stdout?.destroy();
        child.stderr?.destroy();
        child.kill("SIGKILL");
      } catch {
        // Best-effort termination after timeout or saturated capture pipe.
      }
    };
    const timer = options.timeoutMs !== undefined && options.timeoutMs > 0
      ? setTimeout(() => {
        timedOut = true;
        killChild();
      }, options.timeoutMs)
      : undefined;
    const onChunk = (stream: "stdout" | "stderr", chunk: Buffer): void => {
      if (overflow !== undefined || timedOut) return;
      const limit = stream === "stdout"
        ? options.maxStdoutBytes ?? DEFAULT_CAPTURE_LIMIT_BYTES
        : options.maxStderrBytes ?? DEFAULT_CAPTURE_LIMIT_BYTES;
      const next = (stream === "stdout" ? stdoutBytes : stderrBytes) + chunk.byteLength;
      if (next > limit) {
        overflow = stream;
        killChild();
        return;
      }
      if (stream === "stdout") {
        stdoutBytes = next;
        stdout.push(chunk);
      } else {
        stderrBytes = next;
        stderr.push(chunk);
      }
    };
    child.stdout.on("data", (chunk: Buffer) => onChunk("stdout", chunk));
    child.stderr.on("data", (chunk: Buffer) => onChunk("stderr", chunk));
    child.on("error", (error) => {
      if (timer !== undefined) clearTimeout(timer);
      rejectPromise(error);
    });
    child.on("close", (code, signal) => {
      if (timer !== undefined) clearTimeout(timer);
      if (overflow !== undefined) {
        rejectPromise(schemaError(`Process ${overflow} exceeded its capture limit.`, { command, stream: overflow }));
        return;
      }
      resolvePromise({ stdout: Buffer.concat(stdout), stderr: Buffer.concat(stderr), code, signal, timedOut });
    });
  });
}

let cachedGitExecutable:
  | { override: string | undefined; path: string }
  | undefined;

async function pathLookupAbsoluteGit(): Promise<string | undefined> {
  const pathEnv = process.env.PATH ?? "";
  const separator = process.platform === "win32" ? ";" : ":";
  const names = process.platform === "win32" ? ["git.exe", "git.cmd", "git"] : ["git"];
  for (const directory of pathEnv.split(separator)) {
    if (directory === "") continue;
    for (const name of names) {
      const candidate = join(directory, name);
      try {
        const canonical = await realpath(candidate);
        if ((await stat(canonical)).isFile()) return canonical;
      } catch (error) {
        if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
      }
    }
  }
  return undefined;
}

export async function resolveTrustedGitExecutable(): Promise<string> {
  const override = process.env.PAI_LOOP_GIT_PATH;
  if (override !== undefined && !isAbsolute(override)) {
    throw schemaError("The configured Git executable must be an absolute path.");
  }
  if (cachedGitExecutable !== undefined && cachedGitExecutable.override === override) {
    return cachedGitExecutable.path;
  }
  const candidates = override === undefined
    ? process.platform === "win32"
      ? [
        process.env.LOCALAPPDATA === undefined ? "" : join(process.env.LOCALAPPDATA, "Programs", "Git", "mingw64", "bin", "git.exe"),
        process.env.ProgramFiles === undefined ? "" : join(process.env.ProgramFiles, "Git", "mingw64", "bin", "git.exe"),
        process.env.LOCALAPPDATA === undefined ? "" : join(process.env.LOCALAPPDATA, "Programs", "Git", "cmd", "git.exe"),
        process.env.ProgramFiles === undefined ? "" : join(process.env.ProgramFiles, "Git", "cmd", "git.exe"),
      ]
      : process.platform === "darwin"
        ? ["/usr/bin/git", "/usr/local/bin/git", "/opt/homebrew/bin/git", "/opt/local/bin/git"]
        : ["/usr/bin/git", "/usr/local/bin/git", "/usr/lib/git-core/git"]
    : [override];
  for (const candidate of candidates) {
    if (candidate === "") continue;
    try {
      const canonical = await realpath(candidate);
      if (!(await stat(canonical)).isFile()) continue;
      cachedGitExecutable = { override, path: canonical };
      return canonical;
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
    }
  }
  if (override === undefined) {
    const fromPath = await pathLookupAbsoluteGit();
    if (fromPath !== undefined) {
      cachedGitExecutable = { override, path: fromPath };
      return fromPath;
    }
  }
  throw schemaError("A trusted absolute Git executable could not be resolved.", {
    override_configured: override !== undefined,
    platform: process.platform,
  });
}

export async function trustedGitExecutable(root: string): Promise<string> {
  const canonical = await resolveTrustedGitExecutable();
  let canonicalRoot = resolve(root);
  try {
    canonicalRoot = await realpath(canonicalRoot);
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
  }
  const containment = relative(comparablePath(canonicalRoot), comparablePath(canonical));
  if (
    containment === ""
    || (containment !== ".." && !containment.startsWith(`..${sep}`) && !isAbsolute(containment))
  ) {
    throw schemaError("The Git executable cannot be resolved from inside the repository.", { path: canonical });
  }
  return canonical;
}

export async function runTrustedGit(
  root: string,
  args: readonly string[],
  options: {
    timeoutMs?: number;
    maxStdoutBytes?: number;
    maxStderrBytes?: number;
    env?: NodeJS.ProcessEnv;
    hardenedConfig?: boolean;
  } = {},
): Promise<CommandCapture> {
  const executable = await trustedGitExecutable(root);
  const fullArgs = options.hardenedConfig
    ? [
      "--no-optional-locks",
      "-c", "core.fsmonitor=false",
      "-c", "core.untrackedCache=false",
      "-c", `core.excludesFile=${nullDevice()}`,
      "-c", `core.attributesFile=${nullDevice()}`,
      "-c", `core.hooksPath=${await emptyHooksDirectory()}`,
      "-C", root,
      ...args,
    ]
    : ["--no-optional-locks", "-C", root, ...args];
  return captureProcess(executable, fullArgs, {
    env: options.env ?? gitEnvironment(executable),
    timeoutMs: options.timeoutMs,
    maxStdoutBytes: options.maxStdoutBytes,
    maxStderrBytes: options.maxStderrBytes,
  });
}
