# UAI Scaling Plugins

Codex plugins for engineering and data workflows across **UAIBot** (robotics and embodied AI) and **UAIDriving** (autonomous driving). [简体中文](README.zh-CN.md)

| Plugin | Use | Host | Version |
|---|---|---|---|
| [Loop Engineering](plugins/loop-engineering/README.md) | Plan, implement and review engineering work with evidence and handoff | Codex | 0.8.1 |
| [Scaling Me](plugins/scaling-me/README.md) | Offline camera 2D and optional LiDAR 3D pre-annotation, pose-based tracking, and MCAP review in Foxglove | Codex + Python CLI | 0.3.0 |

## Install from the repository marketplace

Requires Git and a Codex CLI with plugin marketplace support. From a clone of this repository, register the marketplace once and install either or both plugins:

```sh
codex plugin marketplace add .
codex plugin add loop-engineering@uai-scaling-plugins
codex plugin add scaling-me@uai-scaling-plugins
codex plugin list --marketplace uai-scaling-plugins
```

Start a new Codex thread and invoke `$loop-engineering status` or `$scaling-me`.

### Loop Engineering prerequisites

Requires Node.js 22 or newer (and Linux `bubblewrap` for managed child sessions and isolated command evidence). For native agent profiles (`python3 plugins/loop-engineering/tooling/sync-native-agents.py --apply`), prerequisites, and validation commands, see the [plugin guide](plugins/loop-engineering/README.md). Run plugin development commands from `plugins/loop-engineering/`.

### Scaling Me Python CLI setup and upgrades

The Scaling Me CLI requires Python 3.10 or later (CI tests Python 3.10, 3.12, and 3.13).

**Upgrading from 0.1.0 / 0.2.0 standalone skill.** Move the legacy user-installed skill directory outside `${CODEX_HOME:-$HOME/.codex}/skills` before enabling the plugin to avoid duplicate `$scaling-me` registrations. Existing virtual environments, input recordings, and `XDG_CONFIG_HOME` model bindings remain compatible.

```sh
skills_dir="${CODEX_HOME:-$HOME/.codex}/skills"
if [ -d "$skills_dir/scaling-me" ]; then
  backup_root="$HOME/.local/share/scaling-me/backups"
  mkdir -p "$backup_root" &&
    backup_dir=$(mktemp -d "$backup_root/legacy.XXXXXXXX") &&
    mv "$skills_dir/scaling-me" "$backup_dir/scaling-me" &&
    printf '%s\n' "$backup_dir/scaling-me"
fi
```

Install the CLI in its own virtual environment (the version check should print `0.3.0`):

```sh
python3 -m venv "$HOME/.venvs/scaling-me-0.3.0"
. "$HOME/.venvs/scaling-me-0.3.0/bin/activate"
python -m pip install ./plugins/scaling-me
scaling-me --help
python -c 'from importlib.metadata import version; print(version("scaling-me"))'
```

#### Run offline pre-annotation

Prepare the six camera ONNX files using the [model guide](plugins/scaling-me/models/README.md). Set `MODELS_DIR` to their directory, `DATASET` to a supported recording or standard Clip, and `NEW_RESULT` to a new directory outside the input. The default camera backend uses ONNX Runtime on CPU. Set the same configuration directory whenever you return to this environment.

```sh
export XDG_CONFIG_HOME="$HOME/.config/scaling-me-0.3.0"
scaling-me prepare-models --models-dir "$MODELS_DIR"
```

For LiDAR 3D detection, set `LIDAR_BUNDLE` to the prepared CenterPoint bundle and run `scaling-me prepare-lidar --bundle "$LIDAR_BUNDLE"`. Tracking uses ego poses when available.

```sh
scaling-me "$DATASET" --output "$NEW_RESULT"
scaling-me verify "$NEW_RESULT"
```

Open `preview.mcap` in Foxglove and import `layout.json` from the same result directory. Strict verification needs the original inputs and the bound model artifacts. M18 geometry is marked `DIAGNOSTIC_ONLY`. See the [screenshots and seven-camera layout](plugins/scaling-me/README.md), [offline guide](plugins/scaling-me/skills/scaling-me/references/offline.md) and [agent instructions](plugins/scaling-me/skills/scaling-me/SKILL.md).

## Upgrading from PI Loop Engineering

Remove the previous installation using its original host, including any Cursor local-plugin link, and register the marketplace above. Keep existing project evidence. Start a fresh workspace to validate the new installation and create a current authorization grant when starting a new task. Use `$loop-engineering status` for progress and `$loop-engineering knowledge` for knowledge queries. Version 0.8.1 ships one public skill for Codex. The former standalone release executor and the Claude Code/Cursor integrations are retired in this version.

The full Linux regression matrix uses Ubuntu 22.04 and Node 22/24. The sealed 0.8.1 C++ profile expects compiler helpers under its declared system library roots. Distributions that place cc1plus under /usr/libexec/gcc can fail compiler preflight. Check the preflight result before running C++ evidence commands.

## Repository layout and license

`plugins/` holds self-contained installable plugins indexed by [`.agents/plugins/marketplace.json`](.agents/plugins/marketplace.json). See the [Scaling Me skill and CLI guide](plugins/scaling-me/skills/scaling-me/SKILL.md) and its [AGPL-3.0-only license](plugins/scaling-me/LICENSE). The [repository license](LICENSE) is AGPL-3.0-only. See the [component license](plugins/loop-engineering/LICENSE) and retained source notices for Loop Engineering.
