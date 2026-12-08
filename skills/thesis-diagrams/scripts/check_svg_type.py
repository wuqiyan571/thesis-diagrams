"""Measure the final Word text size of a self-contained, editable template SVG."""
import argparse
import math
import re
import sys
from pathlib import Path
from xml.etree import ElementTree as ET


NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
PX_PER_UNIT = {"": 1, "px": 1, "pt": 96 / 72, "mm": 96 / 25.4,
               "cm": 96 / 2.54, "in": 96, "pc": 16}
TARGET_PT = 10.5


def numbers(value):
    parts = re.split(r"[\s,]+", value.strip())
    if not all(re.fullmatch(NUMBER, part) for part in parts):
        raise ValueError(f"无法解析数值 {value!r}")
    result = [float(part) for part in parts]
    if not all(math.isfinite(number) for number in result):
        raise ValueError("尺寸须为有限数值")
    return result


def pixels(value, parent_size=None):
    match = re.fullmatch(rf"({NUMBER})([a-z%]*)", value.strip(), re.I)
    if match:
        amount, unit = float(match[1]), match[2].lower()
        if unit in PX_PER_UNIT:
            result = amount * PX_PER_UNIT[unit]
        elif parent_size is not None and unit in ("em", "%"):
            result = amount * parent_size / (100 if unit == "%" else 1)
        else:
            raise ValueError(f"无法独立测算尺寸 {value!r}")
        if math.isfinite(result) and result > 0:
            return result
    raise ValueError(f"尺寸须为正数并使用受支持的单位，收到 {value!r}")


def uniform_scale(transform):
    scale = 1
    remainder = transform.strip()
    while remainder:
        match = re.match(r"([a-zA-Z]+)\s*\(([^()]*)\)\s*,?\s*", remainder)
        if not match:
            raise ValueError(f"无法解析变换 {transform!r}")
        name, args = match[1], numbers(match[2])
        if name == "scale" and len(args) in (1, 2) and math.isclose(abs(args[0]), abs(args[-1])):
            scale *= abs(args[0])
        elif not ((name == "translate" and len(args) in (1, 2)) or
                  (name == "rotate" and len(args) in (1, 3))):
            raise ValueError(f"变换 {name} 超出样例测算范围，请在最终版面核对")
        remainder = remainder[match.end():]
    return scale


def name_of(element):
    return element.tag.rsplit("}", 1)[-1]


def visible_text_sizes(element, inherited_size=16, inherited_scale=1, is_root=True):
    name = name_of(element)
    if name in {"defs", "metadata", "title", "desc"}:
        return
    if name in {"use", "foreignObject", "textPath", "image", "symbol"} or (name == "svg" and not is_root):
        raise ValueError(f"{name} 的内容需要单独渲染，不能确认整图字号")
    props = dict(element.attrib)
    for item in props.get("style", "").split(";"):
        if ":" in item:
            key, value = item.split(":", 1)
            props[key.strip()] = value.strip()
    if props.get("display") == "none":
        return
    if any(key in props for key in ("font", "font-size-adjust", "scale")):
        raise ValueError("存在需要完整排版引擎解析的字体或缩放样式")
    size_value = props.get("font-size", "inherit")
    size = inherited_size if size_value == "inherit" else pixels(size_value, inherited_size)
    scale = inherited_scale * uniform_scale(props.get("transform", ""))
    if name in {"text", "tspan"}:
        literal = (element.text or "") + "".join(child.tail or "" for child in element)
        if literal.strip():
            yield size * scale
    for child in element:
        yield from visible_text_sizes(child, size, scale, is_root=False)


def measure(path, width_mm):
    data = path.read_bytes()
    root = ET.fromstring(data)
    if name_of(root) != "svg":
        raise ValueError("根元素须为 svg")
    if b"<?xml-stylesheet" in data or any(name_of(e) in {"style", "link", "script"} for e in root.iter()):
        raise ValueError("含样式表或脚本的 SVG 请按实际渲染结果核对")
    viewbox = numbers(root.get("viewBox", ""))
    if len(viewbox) != 4 or min(viewbox[2:]) <= 0:
        raise ValueError("需要有效的 viewBox")
    native_width = pixels(root.attrib["width"]) if "width" in root.attrib else None
    if native_width and "height" in root.attrib:
        native_height = pixels(root.attrib["height"])
        if not math.isclose(native_width/native_height, viewbox[2]/viewbox[3], rel_tol=.002):
            raise ValueError("视口与 viewBox 宽高比不同，请按实际版面核对")
    if width_mm is None:
        if native_width is None:
            raise ValueError("请提供实际插图宽度 --width-mm")
        width_mm = native_width * 25.4 / 96
    if not math.isfinite(width_mm) or width_mm <= 0:
        raise ValueError("实际插图宽度必须是正数")
    pt_per_unit = width_mm * 72 / 25.4 / viewbox[2]
    sizes = [size * pt_per_unit for size in visible_text_sizes(root)]
    if not sizes:
        raise ValueError("没有可测算的 SVG 文字")
    return width_mm, sizes


def main():
    parser = argparse.ArgumentParser(description="按锁定纵横比的 Word 插图宽度测算样例式 SVG 的最终字号。")
    parser.add_argument("svg", type=Path, nargs="+", help="一个或多个 SVG 文件")
    parser.add_argument("--width-mm", type=float, help="最终插入宽度（毫米），省略时采用 SVG 物理宽度")
    args = parser.parse_args()
    status = 0
    for path in args.svg:
        try:
            width, sizes = measure(path, args.width_mm)
        except (OSError, ET.ParseError, ValueError) as exc:
            print(f"{path.name}: 无法测算。{exc}", file=sys.stderr)
            status = 2
            continue
        # Tolerate rounding when a document stores physical dimensions as integers.
        ok = all(math.isclose(size, TARGET_PT, abs_tol=.05) for size in sizes)
        result = "符合五号" if ok else "需调整字号或插入宽度"
        print(f"{path.name}: {width:.2f} mm, {min(sizes):.2f}–{max(sizes):.2f} pt, {result}")
        if not ok:
            status = max(status, 1)
    return status


if __name__ == "__main__":
    sys.exit(main())
