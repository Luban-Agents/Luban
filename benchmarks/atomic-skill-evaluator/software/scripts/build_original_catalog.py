import json,copy
from pathlib import Path
root=Path(__file__).resolve().parents[1]
d=json.loads((root/'catalogs/v2.3/atomic_skills.json').read_text())
bindings={'P01':'Qwen3-VL-8B-Instruct grounding + SAM3 geometric prompt refinement','P02':'SAM3 box-conditioned masks','P04':'DepthAnything metric-small RGB inference with frozen independent affine calibration','P06':'Qwen3-VL-8B-Instruct attribute VQA','P09':'Qwen3-VL-8B-Instruct state VQA'}
for s in d['skills']:
 if s['id'] not in bindings:continue
 s['version']='2.5.0';s['metadata']['implementation']=bindings[s['id']];s['metadata']['restored_from']='2.3.0';s['metadata']['name_function_inputs_outputs_preserved']=True
 s['metadata']['replaces_v2_4_substitution']=True;s['executor']['implementation_status']='implemented';s['verifier']['implementation_status']='implemented';s['maturity']='backend_bound'
 if s['id']=='P01':
  s['termination']['timeout_s']=10;s['executor']['timeout_s']=10;s['timeout_policy']['hard_deadline_s']=10
  s['metadata']['timeout_revision_reason']='Bounded grounding and segmentation model pipeline, measured 3-6 seconds including cold start; original 4s metadata was insufficient.'
d['catalog_version']='2.5.0';d['description']='恢复五项原感知技能的名称、功能与输入输出，保留原RGB深度模型语义。P01以真实双模型完成定位与边界细化，有限时限修订为10秒，其余59项原契约保持。'
p=root/'catalogs/v2.5';p.mkdir(exist_ok=False);(p/'atomic_skills.json').write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n')
