"""Local reference inference and ONNX export for the six A1 clip-tagging models."""
import argparse
import json
from pathlib import Path

KEYS = ("weather", "det", "lamp", "lanes", "scenario", "domain")
CLASSIFIERS = ("weather", "scenario")
EXPORTABLE = (*CLASSIFIERS, "det")

def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))

def torch_model(key, root):
    if key == "det":
        from transformers import RTDetrV2ForObjectDetection
        return RTDetrV2ForObjectDetection.from_pretrained(str(root), local_files_only=True).eval()
    from safetensors.torch import load_file
    import timm
    cfg = read_json(root / "config.json")
    model = timm.create_model(cfg["architecture"], pretrained=False, **cfg["model_args"])
    model.load_state_dict(load_file(str(root / "model.safetensors")), strict=True)
    return model.eval()

def prep_image(image, runtime):
    import numpy as np
    from PIL import Image
    recipe = runtime["preprocess"]
    resize = getattr(Image, "Resampling", Image)
    interpolation = getattr(resize, recipe["interpolation"].upper())
    h, w = runtime["input"]["shape"][-2:]
    pixels = np.asarray(image.resize((w, h), resample=interpolation), dtype=np.float32)
    pixels *= np.float32(recipe["scale"])
    if "mean" in recipe:
        pixels = (pixels - np.asarray(recipe["mean"], dtype=np.float32)) / np.asarray(recipe["std"], dtype=np.float32)
    return np.ascontiguousarray(pixels.transpose(2, 0, 1)[None])

def load_image(args):
    from PIL import Image
    with Image.open(args.image) as f:
        rgb = f.convert("RGB")
    if args.model != "lamp":
        if args.roi or args.cropped_roi:
            raise ValueError("ROI options apply to the lamp model only")
        return rgb
    if args.cropped_roi:
        return rgb
    if args.roi:
        x1, y1, x2, y2 = args.roi
        if not (0 <= x1 < x2 <= rgb.width and 0 <= y1 < y2 <= rgb.height):
            raise ValueError("ROI must be inside the original image, in xyxy pixels")
        return rgb.crop((x1,y1,x2,y2))
    raise ValueError("For lamp, pass --roi x1 y1 x2 y2 or --cropped-roi")

def run_native(key, root, image, x, device):
    import torch
    net = torch_model(key,root).to(device)
    with torch.inference_mode():
        if key=="det":
            from transformers import RTDetrImageProcessor
            proc = RTDetrImageProcessor.from_pretrained(str(root),local_files_only=True)
            pixel_values = proc(images=image,return_tensors="pt")["pixel_values"].to(device)
            out = net(pixel_values=pixel_values)
            return [out.logits.float().cpu().numpy(),out.pred_boxes.float().cpu().numpy()]
        return [net(torch.from_numpy(x).to(device)).float().cpu().numpy()]

def run_onnx(path, x, device):
    import onnxruntime as ort
    providers = ["CPUExecutionProvider"]
    if device=="cuda":
        if "CUDAExecutionProvider" not in ort.get_available_providers():
            raise RuntimeError("Install onnxruntime-gpu and compatible CUDA/cuDNN libraries")
        providers.insert(0,"CUDAExecutionProvider")
    sess = ort.InferenceSession(str(path),providers=providers)
    if device=="cuda" and "CUDAExecutionProvider" not in sess.get_providers():
        raise RuntimeError("CUDA provider failed to initialize")
    return sess.run(None,{sess.get_inputs()[0].name:x})

def run_engine(path, x, config):
    import tensorrt as trt
    import torch

    logger = trt.Logger(trt.Logger.WARNING)
    trt.init_libnvinfer_plugins(logger, "")
    runtime = trt.Runtime(logger)
    engine = runtime.deserialize_cuda_engine(path.read_bytes())
    if engine is None:
        raise RuntimeError(f"Could not load {path}. Rebuild with this GPU and TensorRT version.")
    context = engine.create_execution_context()
    if context is None:
        raise RuntimeError("Could not create a TensorRT execution context")

    input_name = config["input"]["name"]
    expected_names = {input_name, *(spec["name"] for spec in config["outputs"])}
    engine_names = {engine.get_tensor_name(i) for i in range(engine.num_io_tensors)}
    if engine_names != expected_names or engine.get_tensor_mode(input_name) != trt.TensorIOMode.INPUT:
        raise ValueError("Engine bindings do not match the selected model")
    if any(engine.get_tensor_dtype(name) != trt.float32 for name in engine_names):
        raise ValueError("Expected FP32 input/output bindings for the A1 deployment profile")
    if -1 in tuple(engine.get_tensor_shape(input_name)):
        if not context.set_input_shape(input_name, tuple(x.shape)):
            raise ValueError(f"Unsupported input shape {x.shape}")
    if tuple(context.get_tensor_shape(input_name)) != tuple(x.shape):
        raise ValueError(f"Engine input does not accept {x.shape}")

    input_tensor = torch.from_numpy(x).to("cuda").contiguous()
    buffers = {input_name: input_tensor}
    for specification in config["outputs"]:
        name = specification["name"]
        shape = tuple(context.get_tensor_shape(name))
        if shape != tuple(specification["shape"]) or engine.get_tensor_mode(name) != trt.TensorIOMode.OUTPUT:
            raise ValueError(f"Unexpected engine output {name} {shape}")
        buffers[name] = torch.empty(shape, dtype=torch.float32, device=input_tensor.device)
    for name, tensor in buffers.items():
        if not context.set_tensor_address(name, tensor.data_ptr()):
            raise RuntimeError(f"Could not bind {name}")
    stream = torch.cuda.current_stream(input_tensor.device)
    if not context.execute_async_v3(stream.cuda_stream):
        raise RuntimeError("TensorRT execution failed")
    stream.synchronize()
    return [buffers[spec["name"]].cpu().numpy() for spec in config["outputs"]]

def boxes_from_outputs(logits, boxes, labels, width, height, threshold):
    import numpy as np
    # The fixed processor uses focal-loss scores and top num_queries across all Q*C pairs.
    probs = 1.0/(1.0+np.exp(-np.clip(logits[0],-80,80)))
    flat = probs.ravel()
    order = np.argsort(-flat,kind="stable")[:logits.shape[1]]
    detections = []
    for index in order:
        conf = float(flat[index])
        if conf<=threshold:
            break
        q, cls = divmod(int(index),probs.shape[1])
        x,y,w,h = (float(v) for v in boxes[0,q])
        x1, x2 = np.clip([(x - w / 2) * width, (x + w / 2) * width], 0, width)
        y1, y2 = np.clip([(y - h / 2) * height, (y + h / 2) * height], 0, height)
        if x1 >= x2 or y1 >= y2:
            continue
        detections.append({"label_id":cls,"label":labels[str(cls)],"score":conf,"xyxy":[float(x1),float(y1),float(x2),float(y2)]})
    return detections

def infer(args):
    import numpy as np
    key = args.model
    root = args.root / key
    rt = read_json(root / "a1_runtime.json")
    img = load_image(args)
    x = prep_image(img,rt)
    if args.engine is not None:
        if args.device != "cuda":
            raise ValueError("--engine requires --device cuda")
        raw = run_engine(args.engine, x, rt)
        backend = "tensorrt"
    elif key not in EXPORTABLE or args.onnx is not None:
        path = args.onnx or root / rt["weight"]
        raw = run_onnx(path,x,args.device)
        backend = "onnxruntime"
    else:
        raw = run_native(key,root,img,x,args.device)
        backend = "pytorch"
    raw_shapes=[list(v.shape) for v in raw]
    expected=[list(v["shape"]) for v in rt["outputs"]]
    if raw_shapes!=expected or not all(np.isfinite(v).all() for v in raw):
        raise ValueError(f"Unexpected output shapes or non-finite values: {raw_shapes}")
    result={"model":key,"device":args.device,"backend":backend,
            "raw_shapes":raw_shapes,"image_size_wh":list(img.size)}
    if key in CLASSIFIERS or key=="lamp":
        score=raw[0][0].astype(np.float64)
        if key in CLASSIFIERS:
            exp=np.exp(score-score.max())
            score=exp/exp.sum()
            names=read_json(root/"config.json")["label_names"]
        else:
            names=(root/"lamp_labels.txt").read_text(encoding="utf-8").splitlines()
        index=int(score.argmax())
        result.update(label=names[index],index=index,score=float(score[index]),scores=score.tolist())
    elif key=="det":
        labels=read_json(root/"config.json")["id2label"]
        result["detections"]=boxes_from_outputs(raw[0],raw[1],labels,*img.size,args.threshold)
    else:
        mask=(raw[0][0]>args.logit_cutoff).astype(np.uint8)
        result["foreground_pixels"]=mask.sum(axis=(1,2)).tolist()
        result["channels"]=rt["outputs"][0]["semantics"]
        if args.mask:
            args.mask.parent.mkdir(parents=True,exist_ok=True)
            with args.mask.open("wb") as f:
                np.savez_compressed(f,mask=mask)
            result["mask_file"]=str(args.mask)
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))

def export_model(args):
    import torch
    import onnx
    key=args.model
    root=args.root/key
    rt=read_json(root/"a1_runtime.json")
    model=torch_model(key,root)
    if key=="det":
        class DetectionOutputs(torch.nn.Module):
            def __init__(self, detector):
                super().__init__()
                self.detector=detector
            def forward(self, pixel_values):
                result=self.detector(pixel_values=pixel_values,return_dict=True)
                return result.logits,result.pred_boxes
        model=DetectionOutputs(model).eval()
    args.output.parent.mkdir(parents=True,exist_ok=True)
    tmp=args.output.with_suffix(".partial.onnx")
    x=torch.zeros(rt["input"]["shape"],dtype=torch.float32)
    with torch.inference_mode():
        torch.onnx.export(model,x,str(tmp),input_names=[rt["input"]["name"]],
                          output_names=[v["name"] for v in rt["outputs"]],
                          opset_version=17,dynamo=False,do_constant_folding=True)
    onnx.checker.check_model(str(tmp))
    tmp.replace(args.output)
    print(f"Exported batch-1 FP32 graph: {args.output}")

def main():
    p=argparse.ArgumentParser(description=__doc__)
    actions=p.add_subparsers(dest="action",required=True)
    run=actions.add_parser("infer")
    run.add_argument("--root",type=Path,default=Path(__file__).resolve().parents[1] / "prepared" / "source")
    run.add_argument("--model",choices=KEYS,required=True)
    run.add_argument("--image",type=Path,required=True)
    run.add_argument("--device",choices=["cpu","cuda"],default="cpu")
    artifact = run.add_mutually_exclusive_group()
    artifact.add_argument("--onnx",type=Path,help="run a local ONNX graph")
    artifact.add_argument("--engine",type=Path,help="run a locally built TensorRT 10.x .plan with --device cuda")
    group=run.add_mutually_exclusive_group()
    group.add_argument("--roi",type=int,nargs=4,metavar=("X1","Y1","X2","Y2"))
    group.add_argument("--cropped-roi",action="store_true")
    run.add_argument("--mask",type=Path,help="lanes/domain output as uint8 C,H,W NPZ")
    run.add_argument("--threshold",type=float,default=0.5,help="RT-DETR score threshold")
    run.add_argument("--logit-cutoff",type=float,default=0.0,help="lanes/domain logit threshold")
    exp=actions.add_parser("export")
    exp.add_argument("--root",type=Path,default=Path(__file__).resolve().parents[1] / "prepared" / "source")
    exp.add_argument("--model",choices=EXPORTABLE,required=True)
    exp.add_argument("--output",type=Path,required=True)
    args=p.parse_args()
    if args.action=="export":
        export_model(args)
    else:
        if args.mask and args.model not in ("lanes","domain"):
            p.error("--mask applies to lanes/domain")
        if not 0<=args.threshold<=1:
            p.error("--threshold must be between 0 and 1")
        infer(args)

if __name__ == "__main__":
    main()
