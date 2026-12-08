# UAI Scaling Plugins

UAI 的 Codex 插件仓，服务 **UAIBot**（机器人与具身智能）和 **UAIDriving**（自动驾驶）的工程与数据工作流。[English](README.md)

| 插件 | 用途 | 宿主 | 版本 |
|---|---|---|---|
| [Loop Engineering](plugins/loop-engineering/README.zh-CN.md) | 工程任务规划、实施、独立审查、证据归档与交接 | Codex | 0.8.1 |
| [Scaling Me](plugins/scaling-me/README.md) | 离线相机 2D 与可选 LiDAR 3D 预标注、基于位姿的跟踪及 Foxglove MCAP 回读 | Codex + Python CLI | 0.3.0 |

## 通过仓库市场安装

准备 Git 以及支持插件市场的 Codex CLI。在本仓库的本地检出目录运行一次市场注册，按需安装两个插件：

```sh
codex plugin marketplace add .
codex plugin add loop-engineering@uai-scaling-plugins
codex plugin add scaling-me@uai-scaling-plugins
codex plugin list --marketplace uai-scaling-plugins
```

开启新的 Codex 会话，分别使用 `$loop-engineering status` 或 `$scaling-me`。

### Loop Engineering 运行前提

需要 Node.js 22 或更高版本（受管子会话与隔离命令证据需要 Linux `bubblewrap`）。原生角色配置（`python3 plugins/loop-engineering/tooling/sync-native-agents.py --apply`）、前提条件及验证命令见[插件指南](plugins/loop-engineering/README.zh-CN.md)。开发命令的工作目录为 `plugins/loop-engineering/`。

### Scaling Me Python CLI 安装与升级

Scaling Me CLI 要求 Python 3.10 或更高版本（仓库 CI 覆盖 Python 3.10、3.12 与 3.13）。

**从 0.1.0 / 0.2.0 独立 Skill 升级。** 启用插件版之前，先将旧的手工拷贝目录移出 `${CODEX_HOME:-$HOME/.codex}/skills` 以避免 `$scaling-me` 重名冲突；已有虚拟环境、原始录制与 `XDG_CONFIG_HOME` 模型绑定可继续复用。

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

用独立虚拟环境安装 CLI（最后一条命令应输出 `0.3.0`）：

```sh
python3 -m venv "$HOME/.venvs/scaling-me-0.3.0"
. "$HOME/.venvs/scaling-me-0.3.0/bin/activate"
python -m pip install ./plugins/scaling-me
scaling-me --help
python -c 'from importlib.metadata import version; print(version("scaling-me"))'
```

#### 首次运行离线预标注

按[模型准备指南](plugins/scaling-me/models/README.md)准备六个相机 ONNX。将 `MODELS_DIR` 设为模型目录，`DATASET` 设为支持的录制或标准 Clip，`NEW_RESULT` 设为输入目录之外的新目录。相机默认使用 ONNX Runtime CPU 推理。以后打开新终端时，激活同一虚拟环境并设置相同的配置目录。

```sh
export XDG_CONFIG_HOME="$HOME/.config/scaling-me-0.3.0"
scaling-me prepare-models --models-dir "$MODELS_DIR"
```

如需 LiDAR 3D 检测，将 `LIDAR_BUNDLE` 设为准备好的 CenterPoint 模型包，然后运行 `scaling-me prepare-lidar --bundle "$LIDAR_BUNDLE"`。输入含自车位姿时可关联轨迹。

```sh
scaling-me "$DATASET" --output "$NEW_RESULT"
scaling-me verify "$NEW_RESULT"
```

在 Foxglove 中打开结果目录的 `preview.mcap`，并导入同目录的 `layout.json`。严格回读需要保留原始输入和已绑定的模型工件。M18 的几何结果标记为 `DIAGNOSTIC_ONLY`。参见[实片截图与七相机布局](plugins/scaling-me/README.md)、[离线运行指南](plugins/scaling-me/skills/scaling-me/references/offline.md)和 [Agent 指令](plugins/scaling-me/skills/scaling-me/SKILL.md)。

## 从 PI Loop Engineering 升级

先通过原宿主移除旧插件及用户创建的 Cursor 本地插件链接，再按上方步骤注册市场。保留已有项目记录，在新工作区验证安装，并在开启新任务时建立当前版本的授权。进度和知识查询分别使用 `$loop-engineering status` 与 `$loop-engineering knowledge`。0.8.1 提供一个 Codex 公开技能入口，旧版的独立发布执行器及 Claude Code、Cursor 集成在本版退役。

Linux 全量回归使用 Ubuntu 22.04 和 Node 22/24。0.8.1 的 C++ 隔离配置从已声明的系统库目录加载编译器组件；把 cc1plus 放在 /usr/libexec/gcc 的发行版可能无法通过编译预检。运行 C++ 证据命令前先核对预检结果。

## 目录与许可

`plugins/` 存放由 [`.agents/plugins/marketplace.json`](.agents/plugins/marketplace.json) 统一索引的独立可安装插件。参见 [Scaling Me 使用说明](plugins/scaling-me/skills/scaling-me/SKILL.md)和[组件许可证](plugins/scaling-me/LICENSE)。[仓库许可](LICENSE)为 AGPL-3.0-only。Loop Engineering 的许可和署名见[组件许可证](plugins/loop-engineering/LICENSE)及源码声明。
