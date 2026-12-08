# 独立安装、预刷与回读

从解压后的 `scaling-me/` 目录运行以下命令。使用 Python 3.10 或以上版本。将命令中的输入路径替换为本地实际路径。使用新虚拟环境和独立配置目录可与旧版并存。安装依赖后可以断网预刷。

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
export XDG_CONFIG_HOME="$PWD/.user-config"
scaling-me prepare-models --models-dir /path/to/onnx
scaling-me prepare-lidar --bundle /path/to/lidar.zip
scaling-me /path/to/dataset --output /path/to/new-result
scaling-me verify /path/to/new-result
```

本机配套的可选 `scaling-me-0.2.0-local-models.zip` 解压后包含 `scaling-me-models/`。进入该目录执行 `sha256sum -c SHA256SUMS.txt`，再将其绝对路径作为 `--models-dir`，将其中的 `lidar.zip` 作为 `--bundle`。

在 `--models-dir` 中提供 `weather.onnx`、`det.onnx`、`lamp.onnx`、`lanes.onnx`、`scenario.onnx` 和 `domain.onnx`。在包内 `scaling_me/resources/models.json` 查阅预期 SHA-256、类别和输入配方。也可提供原部署清单 `--manifest /path/to/label.json`，清单中的相对工件路径相对于该清单解析。改变模型文件位置后重新绑定。回读时保留原数据集、模型绑定清单和 3D 包。

默认六模型通过 Python ONNX Runtime CPU 推理。可选的 TensorRT 清单需要通过 `--runner-dir` 单独提供匹配的原生模块、动态库与 GPU 环境。通过模板 `backend.factory` 接入其他检测头。三维模型按需绑定。退出环境时运行 `deactivate`。

模型固定版本和 Foxglove 实片截图见[项目首页](../../../README.md)。准备或重建权重见[模型准备指南](../../../models/README.md)。

## 输入和模型

- 对 M18-12 样片读取 `m18_12.json` 指定的七路相机 MP4/CSV、前向 EM4 PCAP、RTK PCAP 与冻结标定。每张相机图按 CSV 微秒转换为纳秒。每帧扫描取设备时间中点，最近相机采集差值最多 8 ms，等距选早帧。按点包时间、INS 位姿和外参补偿至扫描中点车辆坐标系。输出 XYZ 单位米，保留回波强度。几何状态为 DIAGNOSTIC_ONLY。
- 对标准 Clip，从 `data/*.json` 的相机时间引用读取原图 JPEG 和标定，按相机去重。存在 `perception/` 时按 PCD 字段读取 VCS 点云并使用元数据关联相机。用 `--config profile.json` 指定前视和相机，例如 `{"front_camera":"front_wide","cameras":["front_wide"]}`。采集键须能精确表示整数纳秒。
- 使用 `det` 对每张图执行原生 RT-DETR 配方。复用已解码的原图框与模型类别、分数。平台整数框丢弃量化后宽或高为零的目标。按前视第一帧到最后一帧的 20%、50%、80% 选择最近采集帧，等距选早帧。短 Clip 的多个锚点落在同一采集帧时只推理一次，记录包含全部百分比。
- 在检查点复用该帧的检测结果，执行 weather、scenario、lanes、domain。沿用 A1 NCHW batch=1 的模型形状和各自归一化。两个掩膜的 CHW 形状分别为 3×80×160、1×320×640。按大端位序解包。画面以青色、黄色、紫色、橙色分别表示本车道左界、右界、其他边界、施工前景。
- 在同一配置中提供可追溯的本车道灯组 ROI。使用 `clip_id` 绑定输入目录名，`ego_lamps` 的键为本片前视检查点真实采集纳秒字符串，值含 `source`、`ego_lane: true` 和原图整数 `xyxy`（右下开区间）。设置 `refine_with_detector: true` 可要求搜索区内有唯一完整交通灯检测。缺少归属或未找到唯一候选时按状态查缺。回放数值测试裁剪只用于双后端比较。
- 在模板中使用本地 2D 适配器时设置 `tasks: [boxes2d]`、`backend.factory: scaling_me.backend:build_backend`、`backend.options: {}`，按部署清单 det 的 `parameters.labels` 填写整数键 `classes`。设 `score_min: 0`、`nms_iou: 1` 保留本地检测头的筛选结果。由通用适配器承载另行验证的 3D 检测头。

## 打开与验收

运行结束后在 Foxglove Desktop 打开打印的 `preview.mcap`，在布局菜单选择“从文件导入”，选同目录的 `layout.json`。在按相机命名的标签页查看类别、分数和原图框。选择 Checkpoint masks 查看前视检查点。在 LiDAR 页查看 vehicle 系米制点云、已绑定模型产生的立方体及逐框 ID。暂停时切换隐藏页签后若出现等待画面，点一下时间轴刷新该页。选取片首、片中、片尾检查，再倒退跳转并重新打开文件。

- `labels/detect2d/<camera>/det/json/<time>.json` 保存每张原图的上游 2D 格式。空 objects 是合法的逐帧结果。
- `model-results.jsonl` 保存逐角色、逐检查点的原生预测、状态、视角、采集时间与模型 SHA-256。在包内的 `scaling_me/recipes.py` 查阅输出张量、掩膜编码和原图框映射。纳秒为 JSON 整数，解析时须保留整数精度。
- `manifest.json` 保存时间轴、配对、源文件指纹、模型部署和几何状态。`scaling-me verify RUN_DIR` 在保留输入及绑定部署清单的机器上复算源指纹，并逐消息回读索引、时间、类别框、掩膜及点云。查看 `verification.json` 的覆盖计数、缺 ROI 数和摘要。
- `--output NEW_DIR` 指定新的输出目录。中断后查看同名 `.partial/failure.json`，修复来源后用新目录重跑。成功目录通过完整回读后发布。输入和历史输出都可复用。


## 实现依据

六模型图像预处理与输出解码取自 MDAS `41f6add2070e` 的 `src/mdas_label/scene/models.py`。查看包内 `scaling_me/recipes.py` 和 `backend.py`。相机时刻、EM4、OEM7、坐标变换与配对采用同版 `tools/mdas-replay/mdas_replay/` 中对应的读取与投影函数。运行所需函数在 `scaling_me/sensors/`，枚举、记录配置与九份冻结标定在 `scaling_me/resources/`。M18 几何结果使用 `DIAGNOSTIC_ONLY` 标志。
