# Third-party materials

The evaluator source in this directory is part of Luban and is licensed under
Apache-2.0 (see the repository LICENSE). It does not bundle model weights,
simulator sources or assets. Users obtain them from their original publishers and
must follow the original terms:

| Component | Source | Terms |
| --- | --- | --- |
| Qwen3-VL-8B-Instruct | [Qwen/Qwen3-VL-8B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct) | Apache-2.0; a copy is in `Qwen3-VL-LICENSE` |
| SAM3 weights and code | [facebook/sam3](https://huggingface.co/facebook/sam3) (gated) and the SAM3 implementation | [SAM License](https://github.com/facebookresearch/sam3/blob/main/LICENSE); request access and review the terms yourself |
| Depth Anything V2 Metric Indoor Small | [depth-anything/Depth-Anything-V2-Metric-Indoor-Small-hf](https://huggingface.co/depth-anything/Depth-Anything-V2-Metric-Indoor-Small-hf) | Apache-2.0; a copy is in `Depth-Anything-V2-LICENSE` |
| RoboCasa | [robocasa/robocasa](https://github.com/robocasa/robocasa) | MIT code; assets CC BY 4.0 with per-asset notices |
| robosuite 1.5.2 | [ARISE-Initiative/robosuite](https://github.com/ARISE-Initiative/robosuite) | MIT |
| MuJoCo, PyBullet, PyFlyt, PyTorch and other Python packages | PyPI / official indexes | Each package's own license, as installed |

Exact package versions used for the recorded evaluation are listed in
`../environment/runtime_packages.json`; model revisions and file digests are in
`../validation/20261028/model_provenance.json`.
