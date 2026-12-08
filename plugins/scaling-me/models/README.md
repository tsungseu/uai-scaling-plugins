# 从固定版本准备模型

从源码根目录在 Linux Bash 中执行。已有通过校验的相机 ONNX 或 3D 附件时，可直接放在 `prepared/models/` 后绑定。源码根目录的 [README](../README.md) 列有各模型的 Hugging Face 链接。

准备脚本的默认目录位于项目根下的 `prepared/source/` 和 `prepared/lidar-source/`。使用只读安装目录时，通过 `--root` 与 `--output` 指定可写工作区。

## 六个相机模型

使用单独的准备环境下载模型和配置。以下导出依赖沿用来源包记录的 PyTorch 2.7.1 工具链。验收用的 CLI 通过部署清单核对最终 ONNX 的 SHA-256。

```bash
python3 -m venv .model-tools
. .model-tools/bin/activate
python -m pip install torch==2.7.1 torchvision==0.22.1 --index-url https://download.pytorch.org/whl/cu126
python -m pip install timm==1.0.19 transformers==4.56.2 onnx==1.18.0 safetensors==0.6.2 'numpy<2' huggingface_hub
mkdir -p prepared/models
python models/fetch_a1_models.py fetch --profile full --root prepared/source
for role in weather det scenario; do
    cp "models/recipes/$role/a1_runtime.json" "prepared/source/$role/"
    python models/a1_model_runner.py export \
        --root prepared/source --model "$role" --output "prepared/models/$role.onnx" || exit 1
done
cp prepared/source/lamp/traffic_light_classifier_mobilenetv2_batch_1.onnx prepared/models/lamp.onnx
cp prepared/source/lanes/models/egolanes_fp32.onnx prepared/models/lanes.onnx
cp prepared/source/domain/models/domainseg_fp32.onnx prepared/models/domain.onnx
(cd prepared/models && sha256sum -c ../../models/camera-onnx.sha256)
```

继续前确认六行均为 `OK`。如导出摘要不同，检查固定提交、配方、依赖版本及权重文件。保留部署清单中的预期摘要。

## LiDAR 附件

默认检测器为 CenterPoint Tiny。若有原 3D 附件，先运行 `unzip -p "$BUNDLE" hf_models.lock.json | cmp - models/lidar/hf_models.lock.json`，确认与本项目固定清单一致后将该附件传给 `--bundle`。从 HF 重建时，使用随包的固定版本清单还原所有引用文件，并从一个新的 `prepared/lidar-source` 目录打包。所需工具为 `huggingface_hub`、GNU coreutils 和 Info-ZIP 的 `zip`。在本包根目录、已安装 huggingface_hub 的准备环境中运行。

```bash
mkdir -p prepared/models
mkdir prepared/lidar-source &&
cp models/lidar/hf_models.lock.json prepared/lidar-source/ &&
python models/lidar/scripts/fetch_hf_models.py fetch --profile all --root prepared/lidar-source &&
python models/lidar/scripts/fetch_hf_models.py verify --profile all --root prepared/lidar-source &&
(
    set -e
    cd prepared/lidar-source
    test ! -e ../models/lidar.zip
    { printf '%s\n' hf_models.lock.json; find models -type f | LC_ALL=C sort; } > files.txt
    while IFS= read -r path; do sha256sum "$path"; done < files.txt > SHA256SUMS.txt
    { cat files.txt; printf '%s\n' SHA256SUMS.txt; } | zip -q ../models/lidar.zip -@
)
```

该 ZIP 使用固定版本的模型和配置，首次绑定时 CLI 会重新校验内部文件并记录本地 ZIP 的摘要。模型准备完毕后运行 `deactivate`，再按根目录 README 安装 CLI。
