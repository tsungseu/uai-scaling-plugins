# M18 与标准 Clip 的 3D 预标注

## 绑定与使用

在解压后的 Skill 目录、已安装六模型 CLI 的 Python 环境中执行。使用附件的 CenterPoint Tiny v4.1 在 CPU 上跑两个 FP32 ONNX。首次绑定会对照 ZIP 的 SHA256SUMS 和 HF 锁文件校验包中六套模型，再试建选中模型的两个推理会话。绑定保存到用户配置目录的 `scaling-me/lidar.json`。处理数据集时重新核对整包摘要。保持绑定路径可读。

```bash
python -m pip install .
scaling-me prepare-lidar --bundle /path/to/scaling-me-models/lidar.zip
scaling-me /path/to/dataset --output /path/to/new-result
```

在 Foxglove 导入本次输出的 `layout.json`，打开 `preview.mcap`，选择 LiDAR。启用 `/lidar/points` 与 `/lidar/boxes`，固定坐标系选 `vehicle`。点云记录 XYZ 米及原始强度，橙色立方体表示检测框，文字含 ID、类别、分数。每帧 `SceneUpdate` 先清除上一帧实体，再按本帧重建，包括空检测帧。时钟采用扫描中点的整数纳秒。标准 Clip 采用 PCD 采集键。

## 模型、坐标与输出

| 环节 | 实现和约定 |
|---|---|
| 本地模型 | `scaling_me/centerpoint.py::Tiny` 读取附件 `hf_models.lock.json`、所选 `ml_package.param.yaml`、两个 ONNX 和 remapper。运行时生成 SHA、HF revision、执行后端及版本记录。以稳定点序为单帧采样顺序，最多 40,000 个 pillar、每 pillar 最多 32 点。|
| 输入张量 | `pillars()` 在前、左、上为正的 FLU 坐标系取单次运动补偿扫描，按模型范围体素化。9 个通道是 XYZ、单 sweep 的零时间差、相对柱内均值的 XYZ、相对柱中心的 XY。强度供显示。encoder 特征散射为 NCHW，再执行 head。配置规定 XY 为 ±76.8 m。|
| 解码 | `decode()` 用每格最高类别 logit 的 sigmoid、距离分档分数及朝向向量模长过滤。按 [长、宽、高] 导出，yaw 为 `-atan2(sin,cos)-π/2` 后归一化，z 采用 head 给出的几何中心。按 0.5 m 圆心抑制、10 m 邻域内有向 BEV IoU 0.1 抑制，再套用随包面积重映射。|
| 坐标与跟踪 | `scaling_me/inputs.py::m18_clouds` 将前向 EM4 补偿到扫描中点的 vehicle 系，用同一时刻 INS 的车到世界位姿做关联。标准 Clip 使用 `sensors["/perception/pcd_in_map"].pose_slerp.pose`；缺位姿时输出检测并清除历史关联。默认逐类最近中心距离门限 3 m，允许中间漏检 2 帧。关联 ID 在每个 Clip 内有效，尺寸与轨迹速度属于不同字段。|
| 文件 | `scaling_me/lidar_export.py::LidarExport.emit` 复用 `assets/annotations.py::write_3d`。在 `labels/annotations/<ts>.json` 写中心、尺寸、yaw、类别与分数。有位姿时在 `labels/lidar_trk_annos/` 写 tracker_id，并按上游平台过滤约定在 `labels/caic_trk_annos/` 写 cube。|
| 双向核验 | `scaling_me/lidar_verify.py` 将每个 SceneUpdate 的时刻、ID、位姿、尺寸、类别、分数与 JSON 对照，将输入点数与 point cloud 对照。在三个前视检查点附近的扫描上统计有框内回波的框数及各框点数。空结果会保留该帧。|

以上头部与节点几何约定可对照模型发布方以及 Autoware 的单元实现。[模型固定提交](https://huggingface.co/AutowareFoundation/lidar_centerpoint/tree/494c8171def40bd36cc2feb323e0a5acbfab132b) · [pillar 特征](https://github.com/autowarefoundation/autoware_universe/blob/main/perception/autoware_lidar_centerpoint/lib/preprocess/preprocess_kernel.cu) · [head 解码](https://github.com/autowarefoundation/autoware_universe/blob/main/perception/autoware_lidar_centerpoint/lib/postprocess/postprocess_kernel.cu) · [ROS 框姿态](https://github.com/autowarefoundation/autoware_universe/blob/main/perception/autoware_lidar_centerpoint/lib/ros_utils.cpp) · [NMS 参数](https://github.com/autowarefoundation/autoware_universe/blob/main/perception/autoware_lidar_centerpoint/config/centerpoint_common.param.yaml)

要接入上游图或 Worker，把模板 YAML 的 `backend.factory` 设为 `scaling_me.centerpoint:build_backend`，`tasks` 设为 `[boxes3d]`，`cameras` 设为空数组，`model_from_vcs` 用零平移及零 yaw。可在 `backend.options.binding` 指定已校验的绑定 JSON。按下表配置 `classes`，设 `score_min: 0`、`nms_iou: 1` 保留本后端的筛选。这个本地可选后端与训练模型工件均独立于通用模板。接入其他推理后端时使用通用的 `build_backend/predict/close` 契约。

```yaml
classes: {0: UNKNOWN, 1: CAR, 2: TRUCK, 3: BUS, 4: TRAILER, 5: MOTORBIKE, 6: BICYCLE, 7: PEDESTRIAN}
```

## 剩余风险与待决项

- 把本次结果作为离线预标注。M18 的官方几何状态是 `DIAGNOSTIC_ONLY`。用经确认的标定批次和人工 3D 真值检查位置、航向、类别、误报、漏报和 ID 切换，再决定生产阈值。
- 按需在目标 Autoware/TensorRT 台架复测 CenterPoint Tiny 和 BEVFusion LiDAR。后一模型用自定义稀疏卷积算子。四个 safetensors 方案需要 `torch-pointcloud`，其中三个还需要兼容的 CUDA/spconv。附件候选的 SHA 校验记录和实际选中模型的推理记录分列在 `manifest.json`。本机 FP32 单扫实验没有给出 4090 时延、FP16 一致性或公开数据集精度。
- 业务灯色仍需同帧可溯源的本车道灯组 ROI。补齐该输入后重跑对应 Clip。3D 框与轨迹来自 LiDAR 检测和关联，不能提供这一业务归属。
