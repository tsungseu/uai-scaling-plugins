import { execFile, spawn } from "node:child_process";
import { constants } from "node:fs";
import { lstat, open, realpath } from "node:fs/promises";
import { isAbsolute, join, relative, resolve, sep } from "node:path";
import { promisify } from "node:util";
// A host devpts mount is not usable from the new user namespace. A private /dev
// supplies a matching devpts instance without exposing host terminals/devices.
const namespaceProfile = ["--unshare-user", "--unshare-pid", "--die-with-parent", "--cap-drop", "ALL", "--bind", "/", "/", "--dev", "/dev", "--proc", "/proc"];
let bwrapSupportsBindFdPromise;
async function bwrapSupportsBindFd(launcher) {
    if (bwrapSupportsBindFdPromise === undefined) {
        bwrapSupportsBindFdPromise = promisify(execFile)(launcher, ["--help"], {
            timeout: 5000,
            env: { PATH: "/usr/bin:/bin", LANG: "C", LC_ALL: "C" },
        })
            .then(({ stdout, stderr }) => `${stdout}\n${stderr}`.includes("--ro-bind-fd"))
            .catch(() => false);
    }
    return bwrapSupportsBindFdPromise;
}
export async function assertManagedProcessAvailable() {
    if (process.platform !== "linux")
        throw new Error("Managed children require a verifiable Linux PID namespace; no process-group fallback is permitted.");
    const launcher = await realpath("/usr/bin/bwrap").catch(() => { throw new Error("Managed children require /usr/bin/bwrap; no process-group fallback is permitted."); });
    try {
        await promisify(execFile)(launcher, [...namespaceProfile, "--", "/usr/bin/true"], { timeout: 5000, env: { PATH: "/usr/bin:/bin", LANG: "C", LC_ALL: "C" } });
    }
    catch {
        throw new Error("The managed Linux PID namespace profile is unavailable; no child reservation was created.");
    }
}
/** Host-selected mount policy only; never populate this from model/project RPC data. */
async function pinReadOnlyPaths(cwd, targets) {
    if (!targets.length)
        return [];
    if (targets.length > 16 || !isAbsolute(cwd) || resolve(cwd) !== cwd || await realpath(cwd) !== cwd)
        throw new Error("Protected paths require a canonical workspace and bounded host policy.");
    const paths = [...new Set(targets)];
    for (const path of paths) {
        const suffix = relative(cwd, path);
        if (!isAbsolute(path) || resolve(path) !== path || !suffix || suffix === ".." || suffix.startsWith(`..${sep}`) || isAbsolute(suffix)) {
            throw new Error("Protected directories must be canonical descendants of the workspace.");
        }
    }
    const pinned = new Map();
    try {
        for (const target of paths) {
            const segments = relative(cwd, target).split(sep);
            let path = cwd;
            let parent = null;
            for (const segment of ["", ...segments]) {
                if (segment)
                    path = join(path, segment);
                const existing = pinned.get(path);
                if (existing) {
                    parent = existing.handle;
                    continue;
                }
                if (pinned.size >= 64)
                    throw new Error("Protected directory ancestry exceeds its bound.");
                const metadata = await lstat(path);
                if (!metadata.isDirectory() || metadata.isSymbolicLink())
                    throw new Error("Protected directory ancestry must contain only real directories.");
                // Resolve children from the already-pinned parent, not from a mutable
                // absolute pathname. These fds are used as bwrap mount sources.
                const handle = await open(parent ? `/proc/self/fd/${parent.fd}/${segment}` : path, constants.O_RDONLY | constants.O_DIRECTORY | constants.O_NOFOLLOW);
                const entry = { path, handle, readOnly: paths.some(protectedPath => path === protectedPath || path.startsWith(protectedPath + sep)) };
                pinned.set(path, entry);
                const opened = await handle.stat();
                if (opened.dev !== metadata.dev || opened.ino !== metadata.ino || await realpath(`/proc/self/fd/${handle.fd}`) !== path)
                    throw new Error("Protected directory changed while being pinned.");
                parent = handle;
            }
        }
        return [...pinned.values()].sort((left, right) => left.path.split(sep).length - right.path.split(sep).length || left.path.localeCompare(right.path));
    }
    catch (error) {
        await Promise.all([...pinned.values()].map(entry => entry.handle.close()));
        throw error;
    }
}
/** Filter internal override variables before spawning managed children while preserving caller environment. */
function filterManagedEnvironment(env) {
    const filtered = {};
    for (const [key, value] of Object.entries(env)) {
        if (value === undefined)
            continue;
        if (key.toUpperCase().startsWith("PAI_LOOP_"))
            continue;
        filtered[key] = value;
    }
    return filtered;
}
/** Pin canonical host control roots outside cwd read-only without invoking cwd-descendant checks. */
async function pinExternalReadOnlyRoots(roots) {
    if (!roots.length)
        return [];
    if (roots.length > 8)
        throw new Error("External protected roots exceed bound.");
    const pinned = [];
    const seen = new Set();
    try {
        for (const raw of roots) {
            if (!isAbsolute(raw) || resolve(raw) !== raw)
                throw new Error("External protected roots must be normalized absolute paths.");
            let metadata;
            try {
                metadata = await lstat(raw);
            }
            catch (error) {
                if (error.code === "ENOENT")
                    continue;
                throw error;
            }
            if (!metadata.isDirectory() || metadata.isSymbolicLink()) {
                throw new Error("External protected root must be a real directory.");
            }
            const canonical = await realpath(raw);
            if (canonical !== raw || seen.has(canonical))
                continue;
            seen.add(canonical);
            const handle = await open(canonical, constants.O_RDONLY | constants.O_DIRECTORY | constants.O_NOFOLLOW);
            const opened = await handle.stat();
            if (opened.dev !== metadata.dev || opened.ino !== metadata.ino || await realpath(`/proc/self/fd/${handle.fd}`) !== canonical) {
                await handle.close();
                throw new Error("External protected directory changed while being pinned.");
            }
            pinned.push({ path: canonical, handle, readOnly: true });
        }
        return pinned.sort((left, right) => left.path.split(sep).length - right.path.split(sep).length || left.path.localeCompare(right.path));
    }
    catch (error) {
        await Promise.all(pinned.map((entry) => entry.handle.close()));
        throw error;
    }
}
/** PID containment with private process/device mounts: preserve caller files,
 * network and configuration. The
 * executable (e.g. codex --sandbox read-only) retains its own permission policy. */
export async function spawnManagedProcess(command, args, options) {
    if (process.platform !== "linux")
        throw new Error("Managed children require a verifiable Linux PID namespace; no process-group fallback is permitted.");
    const launcher = await realpath("/usr/bin/bwrap").catch(() => { throw new Error("Managed children require /usr/bin/bwrap; no process-group fallback is permitted."); });
    const pinnedWorkspace = await pinReadOnlyPaths(options.cwd, options.readOnlyPaths ?? []);
    let pinnedExternal = [];
    try {
        pinnedExternal = await pinExternalReadOnlyRoots(options.externalReadOnlyRoots ?? []);
    }
    catch (error) {
        await Promise.all(pinnedWorkspace.map((entry) => entry.handle.close()));
        throw error;
    }
    const workspacePaths = new Set(pinnedWorkspace.map((entry) => entry.path));
    const pinned = [...pinnedWorkspace, ...pinnedExternal.filter((entry) => !workspacePaths.has(entry.path))];
    const unusedExternal = pinnedExternal.filter((entry) => workspacePaths.has(entry.path));
    if (unusedExternal.length > 0)
        await Promise.all(unusedExternal.map((entry) => entry.handle.close()));
    let useBindFd = false;
    let child;
    let closePinned = Promise.resolve();
    try {
        useBindFd = pinned.length > 0 && await bwrapSupportsBindFd(launcher);
        // Every ancestor is a mountpoint, so renaming it from inside the namespace
        // fails with EBUSY. Only selected subtrees are read-only; siblings stay writable.
        const mounts = useBindFd
            ? pinned.flatMap((entry, index) => [entry.readOnly ? "--ro-bind-fd" : "--bind-fd", String(index + 4), entry.path])
            : pinned.flatMap((entry) => [entry.readOnly ? "--ro-bind" : "--bind", entry.path, entry.path]);
        const extraFds = useBindFd ? pinned.map((entry) => entry.handle.fd) : [];
        child = spawn(launcher, [...namespaceProfile, ...mounts, "--info-fd", "3", "--", command, ...args], { cwd: options.cwd, env: filterManagedEnvironment(process.env), shell: false, detached: true, stdio: ["pipe", "pipe", "pipe", "pipe", ...extraFds] });
    }
    finally {
        closePinned = Promise.all(pinned.map(entry => entry.handle.close()));
    }
    // Capture lifecycle events synchronously before awaiting closePinned so callers
    // never miss spawn/error/close transitions that occur while pinned fds close.
    const spawned = new Promise((resolveSpawn, rejectSpawn) => {
        child.once("spawn", () => resolveSpawn());
        child.once("error", (error) => rejectSpawn(error));
    });
    const closed = new Promise((resolveClose) => {
        child.once("close", (code, signal) => resolveClose({ code, signal }));
    });
    const proof = new Promise((resolveProof, rejectProof) => {
        let bytes = "";
        let settled = false;
        const timer = setTimeout(() => finish(new Error("PID namespace initialization did not produce verifiable identity.")), 5000);
        const finish = (error, pid) => {
            if (settled)
                return;
            settled = true;
            clearTimeout(timer);
            if (error) {
                if (child.pid !== undefined) {
                    try {
                        process.kill(-child.pid, "SIGKILL");
                    }
                    catch { /* Already dead or not spawned. */ }
                }
                rejectProof(error);
            }
            else {
                resolveProof({ namespaceInitPid: pid });
            }
        };
        child.stdio[3].on("data", (chunk) => {
            bytes += chunk.toString("utf8");
            if (bytes.length > 65536) {
                finish(new Error("PID namespace identity response exceeded its bound."));
                return;
            }
            try {
                const value = JSON.parse(bytes);
                const pid = value["child-pid"];
                if (!Number.isSafeInteger(pid) || Number(pid) <= 0 || !Number.isSafeInteger(value["pid-namespace"]))
                    throw new Error("Invalid PID namespace identity response.");
                finish(undefined, Number(pid));
            }
            catch (error) {
                if (!(error instanceof SyntaxError))
                    finish(error);
            }
        });
        child.on("error", error => finish(error));
        child.on("close", () => finish(new Error("Managed child exited before its PID namespace identity was registered.")));
    });
    // Consumers attach await/catch immediately; retain the original rejecting promises.
    void spawned.catch(() => { });
    void proof.catch(() => { });
    await closePinned;
    return { child, proof, spawned, closed };
}
//# sourceMappingURL=managed-process.js.map