# scaling-me

使用本地模型对自动驾驶录制与标准 Clip 做离线预标注，生成逐帧标注、跟踪结果和可在 Foxglove 查看的一组时间同步消息。

## 直接查看样例

下方三张截图展示七路相机、前视掩膜和 LiDAR 轨迹。[七相机布局](foxglove/layouts/seven-camera-lidar.json)可直接下载。运行自己的数据后，在 Foxglove Desktop 打开结果目录的 `preview.mcap`，再导入同目录的 `layout.json`。从完整结果生成可分享小样的命令见[开发和复验](#开发和复验)。

**七路相机。** 下图展示完整实片的片首、片中与片尾，绿色框标示逐图检测结果。

![七路相机检测框](foxglove/screenshots/seven-cameras.jpg)

**前视检查点。** 选择 Checkpoint masks 查看车道边界和区域掩膜。本片缺少可追溯的本车道灯组 ROI，灯色记录为 `missing_ego_lane_roi`。

![前视检查点掩膜](foxglove/screenshots/checkpoint-masks.jpg)

**LiDAR。** 在 vehicle 系中按强度显示点云，橙色框旁显示目标 ID、类别与置信度。本片几何标记为 `DIAGNOSTIC_ONLY`。

![三维检测与跟踪](foxglove/screenshots/lidar-tracks.jpg)

## Hugging Face 模型

以下链接固定到实片验收采用的提交。点击仓库可同时取得该版本的配置、类别和模型说明。

| 相机模型 | Hugging Face 固定版本 | 上游权重与本地部署文件 |
|---|---|---|
| `weather` | [dronefreak/bdd100k-weather-mobilenetv4_conv_small](https://huggingface.co/dronefreak/bdd100k-weather-mobilenetv4_conv_small/tree/e32f64b5406ea9559478e2d341a8065624bf1e8b) | [model.safetensors](https://huggingface.co/dronefreak/bdd100k-weather-mobilenetv4_conv_small/resolve/e32f64b5406ea9559478e2d341a8065624bf1e8b/model.safetensors)，导出为 `weather.onnx` |
| `det` | [PekingU/rtdetr_v2_r18vd](https://huggingface.co/PekingU/rtdetr_v2_r18vd/tree/5650961749fa93567c0d46fc7f43ea4f9e914107) | [model.safetensors](https://huggingface.co/PekingU/rtdetr_v2_r18vd/resolve/5650961749fa93567c0d46fc7f43ea4f9e914107/model.safetensors)，导出为 `det.onnx` |
| `lamp` | [AutowareFoundation/traffic_light_classifier](https://huggingface.co/AutowareFoundation/traffic_light_classifier/tree/527c4905afd8f1bfcc03253529a105f7fa5a6d36) | [traffic_light_classifier_mobilenetv2_batch_1.onnx](https://huggingface.co/AutowareFoundation/traffic_light_classifier/resolve/527c4905afd8f1bfcc03253529a105f7fa5a6d36/traffic_light_classifier_mobilenetv2_batch_1.onnx)，下载后命名为 `lamp.onnx` |
| `lanes` | [AutowareFoundation/ego_lanes](https://huggingface.co/AutowareFoundation/ego_lanes/tree/6208ede64d6928210effbe309f6d706e6ddd5f61) | [models/egolanes_fp32.onnx](https://huggingface.co/AutowareFoundation/ego_lanes/resolve/6208ede64d6928210effbe309f6d706e6ddd5f61/models/egolanes_fp32.onnx)，下载后命名为 `lanes.onnx` |
| `scenario` | [dronefreak/bdd100k-scenario-mobilenetv4_conv_small](https://huggingface.co/dronefreak/bdd100k-scenario-mobilenetv4_conv_small/tree/2617917ac3777a0063e8cd4e425066dfee15cb4d) | [model.safetensors](https://huggingface.co/dronefreak/bdd100k-scenario-mobilenetv4_conv_small/resolve/2617917ac3777a0063e8cd4e425066dfee15cb4d/model.safetensors)，导出为 `scenario.onnx` |
| `domain` | [AutowareFoundation/domain_seg](https://huggingface.co/AutowareFoundation/domain_seg/tree/15c00afaeb620c7b946027470a5dee599c07abd2) | [models/domainseg_fp32.onnx](https://huggingface.co/AutowareFoundation/domain_seg/resolve/15c00afaeb620c7b946027470a5dee599c07abd2/models/domainseg_fp32.onnx)，下载后命名为 `domain.onnx` |

**LiDAR 实片使用 CenterPoint Tiny。** 在发布方的 [固定版本 tiny 目录](https://huggingface.co/AutowareFoundation/lidar_centerpoint/tree/494c8171def40bd36cc2feb323e0a5acbfab132b/tiny) 下载 [pillar encoder](https://huggingface.co/AutowareFoundation/lidar_centerpoint/resolve/494c8171def40bd36cc2feb323e0a5acbfab132b/tiny/pts_voxel_encoder.onnx)、[backbone 与检测头](https://huggingface.co/AutowareFoundation/lidar_centerpoint/resolve/494c8171def40bd36cc2feb323e0a5acbfab132b/tiny/pts_backbone_neck_head.onnx) 及同目录的两个 YAML 配置。

3D 附件清单另外收录五个候选版本。0.3.0 使用这些链接核对附件内容，实际执行的检测器为上面的 Tiny。[bevfusion_lidar](https://huggingface.co/AutowareFoundation/bevfusion/tree/e1bf164b909d3c6c2642012f9b5ee4d827753220)、[pointpillars_nuscenes](https://huggingface.co/torch-pointcloud/pointpillars-multihead.nuscenes.openpcdet/tree/9d042915c2c762f3c4f395a3eeb3093c1f769524)、[centerpoint_voxel](https://huggingface.co/torch-pointcloud/centerpoint-voxel0075.nuscenes.mmdet3d/tree/ec4a05c4186e1cd1c7833fefaedcc65904ca0cc8)、[voxelnext](https://huggingface.co/torch-pointcloud/voxelnext.nuscenes.openpcdet/tree/f809939e7a253a4045b5329325c3d2f466cf5ec5)、[transfusion_l](https://huggingface.co/torch-pointcloud/transfusion-lidar.nuscenes.openpcdet/tree/f84cde21c7343704c4249705ab47d205bdb1c011)。

## 为新数据集出标

按 [模型准备说明](models/README.md) 获取并校验六个相机 ONNX。启用三维检测时，另按该说明准备带清单的 `lidar.zip`。在解压目录运行以下命令，先将 `DATASET` 设为录制或标准 Clip 的绝对路径，将 `RESULT` 设为新的输出目录。

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
export XDG_CONFIG_HOME="$PWD/.user-config"
scaling-me prepare-models --models-dir "$PWD/prepared/models"
# 使用 LiDAR 检测时执行下一行
scaling-me prepare-lidar --bundle "$PWD/prepared/models/lidar.zip"
scaling-me "$DATASET" --output "$RESULT"
scaling-me verify "$RESULT"
```

详见 [离线预刷指南](skills/scaling-me/references/offline.md)。


在新终端中进入同一源码根目录、激活上述虚拟环境并设置相同的 XDG_CONFIG_HOME。为自己的数据出标后，使用结果目录生成的布局，以匹配实际相机与点云。严格回读需要保留原始输入、模型和绑定清单。

## 开发和复验

以 `plugins/scaling-me/` 作为 Codex 插件包通过仓库市场安装（`codex plugin add scaling-me@uai-scaling-plugins`）。Agent 指令见 [SKILL.md](skills/scaling-me/SKILL.md)。Python CLI 使用已安装的发行包，其中安装器将 assets 映射为 scaling_me.templates。修改代码后先重新安装，再从项目根目录运行：

```bash
python -m pip install .
python -I -B -m unittest discover -s tests -v
```

从已验收的七相机 LiDAR 完整结果重建演示包时，执行 `python foxglove/make_preview.py RESULT_DIR OUTPUT_ZIP`。目标文件须是新路径。小样的 SHA256SUMS.txt 可通过 `sha256sum -c SHA256SUMS.txt` 检查。完整推理结果使用 `scaling-me verify`。
