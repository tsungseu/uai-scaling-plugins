# UAI Scaling Plugins

Agent skills and plugins for engineering and data workflows across **UAIBot** (robotics and embodied AI) and **UAIDriving** (autonomous driving). [简体中文](README.zh-CN.md)

| Component | Use | Host | Version |
|---|---|---|---|
| [Loop Engineering](plugins/loop-engineering/README.md) | Plan, implement and review engineering work with evidence and handoff | Codex | 0.8.1 |
| [Scaling Me](skills/scaling-me/README.md) | Offline camera 2D and optional LiDAR 3D pre-annotation, pose-based tracking, and MCAP review in Foxglove | Standalone skill + Python CLI | 0.2.0 |

## Install Loop Engineering

Requires Git, Node.js 22 or newer and a Codex CLI with plugin marketplace support. From a clone of this repository, run:

```sh
codex plugin marketplace add .
codex plugin add loop-engineering@uai-scaling-plugins
codex plugin list --marketplace uai-scaling-plugins
```

Start a new Codex thread and invoke `$loop-engineering status`. For native agent profiles, prerequisites for Linux managed sessions, and validation commands, see the [plugin guide](plugins/loop-engineering/README.md). Run plugin development commands from `plugins/loop-engineering/`.

## Install or upgrade Scaling Me

Use a checkout of this repository and run the commands from its root. The CLI requires Python 3.10 or later. CI uses Python 3.10.

**Upgrading from 0.1.0.** Move the installed skill to a backup outside the Codex skills directory. Keep the old virtual environment, input recordings and model bindings for replaying earlier runs. On a fresh install, skip this step.

```sh
skills_dir="${CODEX_HOME:-$HOME/.codex}/skills"
backup_root="$HOME/.local/share/scaling-me/backups"
mkdir -p "$backup_root" &&
  backup_dir=$(mktemp -d "$backup_root/0.1.0.XXXXXXXX") &&
  mv "$skills_dir/scaling-me" "$backup_dir/scaling-me" &&
  printf '%s\n' "$backup_dir/scaling-me"
```

Copy the tracked skill files into a new Codex skill directory, then install the CLI in its own virtual environment. The version check should print `0.2.0`.

```sh
skills_dir="${CODEX_HOME:-$HOME/.codex}/skills"
mkdir -p "$skills_dir" &&
  mkdir "$skills_dir/scaling-me" &&
  git archive HEAD:skills/scaling-me | tar -x -C "$skills_dir/scaling-me"

python3.10 -m venv "$HOME/.venvs/scaling-me-0.2.0"
. "$HOME/.venvs/scaling-me-0.2.0/bin/activate"
python -m pip install ./skills/scaling-me
scaling-me --help
python -c 'from importlib.metadata import version; print(version("scaling-me"))'
```

### Run offline pre-annotation

Prepare the six camera ONNX files using the [model guide](skills/scaling-me/models/README.md). Set `MODELS_DIR` to their directory, `DATASET` to a supported recording or standard Clip, and `NEW_RESULT` to a new directory outside the input. The default camera backend uses ONNX Runtime on CPU. Set the same configuration directory whenever you return to this environment.

```sh
export XDG_CONFIG_HOME="$HOME/.config/scaling-me-0.2.0"
scaling-me prepare-models --models-dir "$MODELS_DIR"
```

For LiDAR 3D detection, set `LIDAR_BUNDLE` to the prepared CenterPoint bundle and run `scaling-me prepare-lidar --bundle "$LIDAR_BUNDLE"`. Tracking uses ego poses when available.

```sh
scaling-me "$DATASET" --output "$NEW_RESULT"
scaling-me verify "$NEW_RESULT"
```

Open `preview.mcap` in Foxglove and import `layout.json` from the same result directory. Strict verification needs the original inputs and the bound model artifacts. M18 geometry is marked `DIAGNOSTIC_ONLY`. See the [screenshots and seven-camera layout](skills/scaling-me/README.md), [offline guide](skills/scaling-me/references/offline.md) and [agent instructions](skills/scaling-me/SKILL.md).

## Upgrading from PI Loop Engineering

Remove the previous installation using its original host, including any Cursor local-plugin link, and register the marketplace above. Keep existing project evidence. Start a fresh workspace to validate the new installation and create a current authorization grant when starting a new task. Use `$loop-engineering status` for progress and `$loop-engineering knowledge` for knowledge queries. Version 0.8.1 ships one public skill for Codex. The former standalone release executor and the Claude Code/Cursor integrations are retired in this version.

The full Linux regression matrix uses Ubuntu 22.04 and Node 22/24. The sealed 0.8.1 C++ profile expects compiler helpers under its declared system library roots. Distributions that place cc1plus under /usr/libexec/gcc can fail compiler preflight. Check the preflight result before running C++ evidence commands.

## Repository layout and license

`plugins/` holds self-contained installable plugins. Standalone skills live in `skills/`. See the [Scaling Me skill and CLI guide](skills/scaling-me/SKILL.md) and its [AGPL-3.0-only license](skills/scaling-me/LICENSE). The [repository license](LICENSE) is AGPL-3.0-only. See the [component license](plugins/loop-engineering/LICENSE) and retained source notices for Loop Engineering.
