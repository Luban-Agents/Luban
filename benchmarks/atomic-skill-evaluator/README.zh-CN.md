[English](README.md) · 简体中文

# 原子技能评测器

本目录提供原子技能评测所用的执行后端、技能目录和运行入口。

[64 项原子技能清单](../../docs/atomic-skills.zh-CN.md)

## 目录结构

| 路径 | 内容 |
| --- | --- |
| `software/src/omni_atomic_skills` | 技能契约、注册表、组合、运行时与进化引擎 |
| `software/src/atomic_skill_backends` | 各技能的仿真、感知与模型服务后端 |
| `software/src/atomic_skill_app` | 本地工作台：目录浏览、程序检查与轨迹回放 |
| `software/catalogs/v2.1`–`v2.5` | 版本化技能目录，`v2.5` 为评测版本 |
| `software/scripts` | 各组运行器、模型服务及 `evaluate_all.py`／进化编排 |
| `software/tests` | 单元测试（仅需 CPU） |
| `evaluate.sh` | 64 + 25 完整评测的一条命令入口 |
| `environment/` | `runtime_packages.json`（精确包版本）与 `local_paths.example.json` 模板 |
| `calibration/` | 冻结的深度标定 |

## 算力与存储

完整评测同时驻留三路 Qwen3-VL-8B、SAM3 和深度模型，需要两张 48GB 级 NVIDIA GPU，
启动时每张卡至少 40,000MiB 空闲显存、无其他 CUDA 进程、利用率低于 10%。
已验证 Linux x86_64、Ubuntu 22.04、glibc 2.35、NVIDIA driver 580 与 EGL。单张 20GB 或
24GB 卡不在支持范围内。仿真并发默认 4（`--workers` 取 1–8）。默认三轮会检查约 226GB
可用输出空间，建议预留 350GB 磁盘。

模型权重、仿真器源码与资产**不随本仓库分发**，请从原发布方获取（合计约 34GB）
并遵守其条款，见[第三方说明](third_party/NOTICE.md)。

## 准备运行环境

评测器使用三个独立的 Python 3.11 环境，录得结果所用的精确版本见
[`environment/runtime_packages.json`](environment/runtime_packages.json)。

| 键 | 用途 | 主要依赖 |
| --- | --- | --- |
| `sdk_python` | RoboCasa／robosuite 操作类技能 | robocasa（commit `9a3a78680443734786c9784ab661413edb87067b`）及其资产、robosuite 1.5.2、MuJoCo 3.3.1、gymnasium、NumPy、Pillow |
| `native_python` | 原生物理类技能（灵巧手、工具、地面机器人、飞行、云台） | NumPy 1.26.4、SciPy、Pillow、MuJoCo 3.3.1、PyBullet 3.2.7、PyFlyt 0.29.0 |
| `model_python` | 感知模型服务 | PyTorch、transformers 4.57.1、SAM3、accelerate、FastAPI、uvicorn、timm |

下载模型：

| 键 | 模型 |
| --- | --- |
| `qwen_checkpoint` | [Qwen/Qwen3-VL-8B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct)（完整精度，BF16 推理） |
| `sam3_checkpoint` | [facebook/sam3](https://huggingface.co/facebook/sam3) 的 `sam3.pt`（需申请访问） |
| `depth_checkpoint` | [depth-anything/Depth-Anything-V2-Metric-Indoor-Small-hf](https://huggingface.co/depth-anything/Depth-Anything-V2-Metric-Indoor-Small-hf) |

录得结果所用的模型 revision 与文件摘要见
[`validation/20261028/model_provenance.json`](validation/20261028/model_provenance.json)。
然后创建路径文件：

```bash
cp environment/local_paths.example.json environment/local_paths.json
# 填写六个绝对路径
```

`evaluate.sh` 在正式调用前检查每个路径是否存在、各环境能否导入所需模块。

## 运行

```bash
bash evaluate.sh                       # 3 轮 × 50 次，64 项技能 + 25 组程序
bash evaluate.sh --rounds 1 --trials 1 # 快速部署检查（不是正式结果）
bash evaluate.sh --help
```

入口自动选择两张空闲 GPU，启动本轮模型服务，执行各组评测，结束时停止本轮启动的全部进程。
结果写入新的 `evaluations/<时间>/` 目录：`report.md`、`summary.json`、各轮 `attempts.jsonl`、
`failures.jsonl` 和 `logs/`。缺失、失败或未通过独立验证的调用均不计为成功。正式验收要求
每项至少 50 次、单技能严格大于 90%、组合不低于 60%，任一项未达标时返回非零状态。
小样本运行在流程完成时返回 0，但 `summary.json` 中标记 `formal_sample_size=false`。

## 工作台与测试

```bash
cd software
uv venv --python 3.11 && uv pip install -e '.[backends]' pytest scipy
PYTHONPATH=src:scripts .venv/bin/python -m pytest -q
.venv/bin/atomic-skill-software --project . serve --port 18766
```

单元测试只需 CPU，不需要仿真器或模型。

## 评测范围

评测使用 v2.5 技能契约与受控仿真。P01、P02、P04、P06、P09 分别为物体检测、实例分割、
场景深度估计、物体属性识别（颜色、形状）和对象状态估计（开合）。P01 单次时限 10 秒，
其余感知技能 4 秒；物理类技能按后端验证的仿真时间计时，并另存实际耗时。原生组合包含
固定初态的重复执行。结果适用于声明的前置条件，不是实体机器人结果。
