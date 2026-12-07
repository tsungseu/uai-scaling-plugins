# UAI Scaling Plugins

UAI 的技能与插件仓，服务 **UAIBot**（机器人与具身智能）和 **UAIDriving**（自动驾驶）的工程与数据工作流。[English](README.md)

| 组件 | 用途 | 宿主 | 版本 |
|---|---|---|---|
| [Loop Engineering](plugins/loop-engineering/README.zh-CN.md) | 工程任务规划、实施、独立审查、证据归档与交接 | Codex | 0.8.1 |
| [Scaling Me](skills/scaling-me/README.md) | 离线相机 2D 与可选 LiDAR 3D 预标注、基于位姿的跟踪及 Foxglove MCAP 回读 | 独立 Skill 与 Python CLI | 0.2.0 |

## 安装 Loop Engineering

准备 Git、Node.js 22 或更高版本，以及支持插件市场的 Codex CLI。在本仓库的本地检出目录运行：

```sh
codex plugin marketplace add .
codex plugin add loop-engineering@uai-scaling-plugins
codex plugin list --marketplace uai-scaling-plugins
```

开启新的 Codex 会话，输入 `$loop-engineering status`。原生角色配置、Linux 托管会话前提及验证命令见[插件指南](plugins/loop-engineering/README.zh-CN.md)。开发命令的工作目录为 `plugins/loop-engineering/`。

## 安装或升级 Scaling Me

从本仓库根目录执行以下命令。CLI 要求 Python 3.10 或更高版本，仓库 CI 使用 Python 3.10。

**从 0.1.0 升级。** 先将现有 Skill 移至 Codex 技能目录之外备份，保留旧虚拟环境、原始录制和模型绑定，以便回读历史结果。首次安装可跳过这一步。

```sh
skills_dir="${CODEX_HOME:-$HOME/.codex}/skills"
backup_root="$HOME/.local/share/scaling-me/backups"
mkdir -p "$backup_root" &&
  backup_dir=$(mktemp -d "$backup_root/0.1.0.XXXXXXXX") &&
  mv "$skills_dir/scaling-me" "$backup_dir/scaling-me" &&
  printf '%s\n' "$backup_dir/scaling-me"
```

将 Git 中的 Skill 文件复制到新目录，再用独立虚拟环境安装 CLI。最后一条命令应输出 `0.2.0`。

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

### 首次运行离线预标注

按[模型准备指南](skills/scaling-me/models/README.md)准备六个相机 ONNX。将 `MODELS_DIR` 设为模型目录，`DATASET` 设为支持的录制或标准 Clip，`NEW_RESULT` 设为输入目录之外的新目录。相机默认使用 ONNX Runtime CPU 推理。以后打开新终端时，激活同一虚拟环境并设置相同的配置目录。

```sh
export XDG_CONFIG_HOME="$HOME/.config/scaling-me-0.2.0"
scaling-me prepare-models --models-dir "$MODELS_DIR"
```

如需 LiDAR 3D 检测，将 `LIDAR_BUNDLE` 设为准备好的 CenterPoint 模型包，然后运行 `scaling-me prepare-lidar --bundle "$LIDAR_BUNDLE"`。输入含自车位姿时可关联轨迹。

```sh
scaling-me "$DATASET" --output "$NEW_RESULT"
scaling-me verify "$NEW_RESULT"
```

在 Foxglove 中打开结果目录的 `preview.mcap`，并导入同目录的 `layout.json`。严格回读需要保留原始输入和已绑定的模型工件。M18 的几何结果标记为 `DIAGNOSTIC_ONLY`。参见[实片截图与七相机布局](skills/scaling-me/README.md)、[离线运行指南](skills/scaling-me/references/offline.md)和 [Agent 指令](skills/scaling-me/SKILL.md)。

## 从 PI Loop Engineering 升级

先通过原宿主移除旧插件及用户创建的 Cursor 本地插件链接，再按上方步骤注册市场。保留已有项目记录，在新工作区验证安装，并在开启新任务时建立当前版本的授权。进度和知识查询分别使用 `$loop-engineering status` 与 `$loop-engineering knowledge`。0.8.1 提供一个 Codex 公开技能入口，旧版的独立发布执行器及 Claude Code、Cursor 集成在本版退役。

Linux 全量回归使用 Ubuntu 22.04 和 Node 22/24。0.8.1 的 C++ 隔离配置从已声明的系统库目录加载编译器组件；把 cc1plus 放在 /usr/libexec/gcc 的发行版可能无法通过编译预检。运行 C++ 证据命令前先核对预检结果。

## 目录与许可

`plugins/` 存放独立安装的插件。独立 Skill 放在 `skills/`。参见 [Scaling Me 使用说明](skills/scaling-me/SKILL.md)和[组件许可证](skills/scaling-me/LICENSE)。[仓库许可](LICENSE)为 AGPL-3.0-only。Loop Engineering 的许可和署名见[组件许可证](plugins/loop-engineering/LICENSE)及源码声明。
