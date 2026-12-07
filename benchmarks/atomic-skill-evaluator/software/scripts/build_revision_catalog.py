import copy
import json
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[1]
    d = json.loads((root / "catalogs/v2.3/atomic_skills.json").read_text())
    replacements = {
        "P01": (
            "detect_registered_color_objects",
            "已知颜色目标检测",
            "对单帧RGB中的red、green、blue连通区域生成对象候选，适用于分离的高饱和颜色标记。",
        ),
        "P02": (
            "segment_registered_color_instances",
            "已知颜色目标实例分割",
            "对给定检测框中的已知颜色标记生成PNG实例掩码，保持对象ID。",
        ),
        "P04": (
            "decode_calibrated_depth_buffer",
            "标定深度图解码",
            "用已知near/far相机参数将非线性深度缓冲解码为米制深度图。",
        ),
        "P06": (
            "classify_registered_color",
            "有限颜色集合识别",
            "对已定位目标裁剪识别red、green、blue三类颜色，仅处理color属性。",
        ),
        "P09": (
            "estimate_marked_prismatic_state",
            "标记直线机构状态估计",
            "用标定RGB-D中已知半径绿色球标记拟合直线机构位置，以0.025m为开合状态分界。",
        ),
    }
    changes = []
    for s in d["skills"]:
        if s["id"] not in replacements:
            continue
        old = copy.deepcopy(s)
        name, zh, description = replacements[s["id"]]
        s.update(
            name=name,
            name_zh=zh,
            description=description,
            version="2.4.0",
            maturity="backend_bound",
        )
        s["executor"]["adapter_key"] = name
        s["verifier"]["adapter_key"] = "verify_" + name
        s["requires_capabilities"] = ["registered_rgb_depth_sensor"]
        s["preconditions"] = ["固定RGB-D标定与颜色/几何先验有效，输入在已声明范围内"]
        s["progress"] = {
            "stage": "backend_bound",
            "next_step": "完成冻结版本50次独立参考验证",
        }
        s["metadata"]["replacement_of"] = {
            "name": old["name"],
            "name_zh": old["name_zh"],
            "version": old["version"],
        }
        s["metadata"]["replacement_authorization"] = (
            "2026-10-27 user authorized replacing unreliable atomic skill names and contents"
        )
        s["metadata"]["verified_scope"] = description
        if s["id"] == "P04":
            s["inputs"]["properties"].pop("rgb_ref")
            s["inputs"]["properties"]["depth_buffer_ref"] = {
                "type": "string",
                "minLength": 1,
                "description": "相机实际输出的非线性深度缓冲.npy引用",
            }
            s["inputs"]["required"] = [
                "depth_buffer_ref" if x == "rgb_ref" else x
                for x in s["inputs"]["required"]
            ]
        changes.append(
            {
                "id": s["id"],
                "old_name": old["name_zh"],
                "new_name": zh,
                "version": "2.4.0",
                "scope": description,
            }
        )
    d["catalog_version"] = "2.4.0"
    out = root / "catalogs/v2.4"
    out.mkdir(exist_ok=True)
    (out / "atomic_skills.json").write_text(
        json.dumps(d, ensure_ascii=False, indent=2) + "\n"
    )
    (out / "replacements.json").write_text(
        json.dumps(changes, ensure_ascii=False, indent=2) + "\n"
    )
    print(json.dumps(changes, ensure_ascii=False))


if __name__ == "__main__":
    main()
