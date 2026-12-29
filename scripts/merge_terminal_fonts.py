#!/usr/bin/env -S uv run --script
#
# /// script
# requires-python = ">=3.15"
# dependencies = [
#     "blake3>=1.0.12",
#     "fonttools>=4.69.1",
#     "rich>=15.0.0",
#     "typer>=0.30.3",
#     "uharfbuzz>=0.57.0",
# ]
# ///


"""构建合并版或按字符来源拆分的终端字体。"""

from __future__ import annotations

import copy
import json
import re
import shutil
from importlib.metadata import version
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from typing import Annotated

import typer
import uharfbuzz as hb
from blake3 import blake3
from fontTools import subset
from fontTools.merge import Merger
from fontTools.misc.roundTools import otRound
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.pens.transformPen import TransformPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTCollection, TTFont
from fontTools.ttLib.scaleUpem import scale_upem
from rich.console import Console

app = typer.Typer(add_completion=False, pretty_exceptions_show_locals=False)
console = Console()
STYLES = {
    "Regular": "Sarasa-Term-SC-Regular",
    "Bold": "Sarasa-Term-SC-Bold",
    "Italic": "Sarasa-Term-SC-Italic",
    "BoldItalic": "Sarasa-Term-SC-Bold-Italic",
}
SHORTCUT_SYMBOLS = "⇧⌘⇪⌫⌦"
LATIN_RANGES = (
    (0x20, 0xFF),
    (0x100, 0x24F),
    (0x1E00, 0x1EFF),
    (0x2000, 0x206F),
    (0x20A0, 0x20CF),
)
SHAPING_SAMPLES = (
    "ABC abc MWmw 0123456789 0xFF",
    "-> => != == === <= >=",
    "ffi fl",
    "a\u0301",
)


def digest(path: Path) -> str:
    """流式计算内容标识。"""
    hasher = blake3()
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            hasher.update(chunk)
    return hasher.hexdigest()


def install_fonts(output_dir: Path, install_dir: Path) -> None:
    """覆盖安装同家族、同样式字体，拒绝无关文件，并逐文件原子替换。"""
    fonts = sorted(output_dir.glob("*.ttf"))
    for source in fonts:
        target = install_dir / source.name
        if target.exists() and digest(target) != digest(source):
            try:
                with TTFont(source) as new, TTFont(target) as old:
                    if any(
                        new["name"].getDebugName(key) != old["name"].getDebugName(key)
                        for key in (1, 2)
                    ):
                        raise ValueError("家族或样式不同")
            except Exception as error:
                raise ValueError(f"拒绝覆盖无关或无效字体：{target.name}") from error
    install_dir.mkdir(parents=True, exist_ok=True)
    for source in fonts:
        with NamedTemporaryFile(dir=install_dir, suffix=".tmp", delete=False) as temp:
            temporary = Path(temp.name)
        try:
            shutil.copyfile(source, temporary)
            if digest(temporary) != digest(source):
                raise ValueError(f"安装前校验失败：{source.name}")
            temporary.replace(install_dir / source.name)
        finally:
            temporary.unlink(missing_ok=True)


def subset_font(font: TTFont, unicodes: set[int]) -> None:
    """裁剪字符，同时保留连字及其引用字形。"""
    options = subset.Options()
    options.layout_features = ["*"]
    options.name_IDs = ["*"]
    options.name_legacy = True
    options.name_languages = ["*"]
    worker = subset.Subsetter(options=options)
    worker.populate(unicodes=unicodes)
    worker.subset(font)


def scale_layout(value: object, factor: float, seen: set[int]) -> None:
    """同步缩放静态 OpenType 的水平定位数据。"""
    if id(value) in seen:
        return
    seen.add(id(value))
    if isinstance(value, (list, tuple)):
        for item in value:
            scale_layout(item, factor, seen)
    elif hasattr(value, "__dict__"):
        for key, item in vars(value).items():
            if (
                key in {"XPlacement", "XAdvance", "XCoordinate"}
                and item is not None
                or key == "Coordinate"
                and type(value).__name__ == "CaretValue"
            ):
                setattr(value, key, otRound(item * factor))
            elif key in {"XPlaDevice", "XAdvDevice", "XDeviceTable", "DeviceTable"}:
                # 重绘轮廓后丢弃原来的像素级微调。
                setattr(value, key, None)
            else:
                scale_layout(item, factor, seen)


def scale_horizontal(font: TTFont, factor: float) -> None:
    """水平缩放轮廓、占宽及布局，保持高度和基线。"""
    if "glyf" not in font or "fvar" in font:
        raise ValueError("仅支持静态 TrueType 字体")
    glyph_set = font.getGlyphSet()
    replacements = {}
    for name in font.getGlyphOrder():
        recording = DecomposingRecordingPen(glyph_set)
        glyph_set[name].draw(recording)
        pen = TTGlyphPen(None)
        recording.replay(TransformPen(pen, (factor, 0, 0, 1, 0, 0)))
        replacements[name] = pen.glyph()
    font["glyf"].glyphs = replacements
    font["hmtx"].metrics = {
        name: (otRound(width * factor), otRound(lsb * factor))
        for name, (width, lsb) in font["hmtx"].metrics.items()
    }
    for tag in ("GPOS", "GDEF"):
        if tag in font:
            scale_layout(font[tag].table, factor, set())
    if "kern" in font:
        for table in font["kern"].kernTables:
            table.kernTable = {
                pair: otRound(v * factor) for pair, v in table.kernTable.items()
            }
    font["hhea"].caretSlopeRun = otRound(font["hhea"].caretSlopeRun * factor)
    font["OS/2"].xAvgCharWidth = otRound(font["OS/2"].xAvgCharWidth * factor)
    for tag in ("fpgm", "prep", "cvt ", "hdmx", "LTSH", "VDMX"):
        if tag in font:
            del font[tag]


def ligature_glyphs(font: TTFont) -> set[str]:
    """收集编程连字的替代字形与符号，保持它们的连接几何。"""
    table = font["GSUB"].table
    indexes = set()
    for feature in table.FeatureList.FeatureRecord:
        if feature.FeatureTag in {"calt", "liga", "dlig", "rlig"}:
            indexes.update(feature.Feature.LookupListIndex)
    glyph_names = set(font.getGlyphOrder())
    names: set[str] = set()
    seen: set[int] = set()

    def walk(value: object) -> None:
        """遍历上下文查找及间接引用。"""
        if isinstance(value, str):
            if value in glyph_names:
                names.add(value)
        elif isinstance(value, (list, tuple)):
            for item in value:
                walk(item)
        elif isinstance(value, dict):
            for key, item in value.items():
                walk(key)
                walk(item)
        elif hasattr(value, "__dict__") and id(value) not in seen:
            seen.add(id(value))
            if hasattr(value, "LookupListIndex"):
                indexes.add(value.LookupListIndex)
            for item in vars(value).values():
                walk(item)

    processed: set[int] = set()
    while indexes - processed:
        index = next(iter(indexes - processed))
        processed.add(index)
        walk(table.LookupList.Lookup[index])
    # 普通字母数字独立排布；专用替代字形和操作符仍用统一变换。
    names -= {name for cp, name in font.getBestCmap().items() if chr(cp).isalnum()}
    return names


def fit_sidebearings(font: TTFont, factor: float) -> dict[str, int]:
    """优先减少侧边距，过宽才压缩；编程连字保留统一缩放。"""
    if "glyf" not in font or "fvar" in font:
        raise ValueError("仅支持静态 TrueType 字体")
    if font["GDEF"].table.LigCaretList is not None:
        raise ValueError("暂不支持带连字光标定位的来源字体")
    protected = ligature_glyphs(font)
    glyphs = font.getGlyphSet()
    replacements = {}
    transforms = {}
    counts = {"unchanged_scale": 0, "fit_scaled": 0, "ligature_uniform": 0}
    gpos = copy.deepcopy(font["GPOS"])
    old_metrics = dict(font["hmtx"].metrics)
    for name in font.getGlyphOrder():
        bounds = BoundsPen(glyphs)
        glyphs[name].draw(bounds)
        old_width, _ = old_metrics[name]
        new_width = otRound(old_width * factor)
        if name in protected:
            sx, dx = factor, 0
            counts["ligature_uniform"] += 1
        elif bounds.bounds and old_width > 0:
            x_min, _, x_max, _ = bounds.bounds
            # 每边预留目标占宽的 2%，保留一点字符间隔。
            usable_width = new_width * 0.96
            sx = min(1.0, usable_width / (x_max - x_min)) if x_max > x_min else 1.0
            dx = (new_width - (x_min + x_max) * sx) / 2
            counts["unchanged_scale" if sx == 1 else "fit_scaled"] += 1
        else:
            sx, dx = 1.0, 0.0
        recording = DecomposingRecordingPen(glyphs)
        glyphs[name].draw(recording)
        pen = TTGlyphPen(None)
        recording.replay(TransformPen(pen, (sx, 0, 0, 1, dx, 0)))
        replacements[name] = pen.glyph()
        transforms[name] = (sx, dx)
    # 先处理公共表和 hinting，再覆盖为各字形的独立轮廓与侧边距。
    scale_horizontal(font, factor)
    font["glyf"].glyphs = replacements
    font["hmtx"].metrics = {
        name: (
            otRound(width * factor),
            otRound(lsb * transforms[name][0] + transforms[name][1]),
        )
        for name, (width, lsb) in old_metrics.items()
    }

    def anchor(value: object, name: str) -> None:
        """同步字形对应的标记锚点。"""
        if value is not None:
            sx, dx = transforms[name]
            value.XCoordinate = otRound(value.XCoordinate * sx + dx)
            # 重绘后的点索引和像素微调不可沿用。
            value.Format = 1

    for lookup in gpos.table.LookupList.Lookup:
        if lookup.LookupType != 4:
            raise ValueError("仅支持当前 Lilex 的 MarkBase GPOS 表")
        for subtable in lookup.SubTable:
            for name, record in zip(
                subtable.MarkCoverage.glyphs, subtable.MarkArray.MarkRecord, strict=True
            ):
                anchor(record.MarkAnchor, name)
            for name, record in zip(
                subtable.BaseCoverage.glyphs, subtable.BaseArray.BaseRecord, strict=True
            ):
                for value in record.BaseAnchor:
                    anchor(value, name)
    font["GPOS"] = gpos
    return counts


def shape(path: Path, text: str, features: dict[str, bool]) -> list[tuple]:
    """读取实际字体文件并运行连字及定位。"""
    font = hb.Font(hb.Face(path.read_bytes()))
    buf = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    hb.shape(font, buf, features)
    return [
        (i.codepoint, i.cluster, p.x_advance, p.y_advance, p.x_offset, p.y_offset)
        for i, p in zip(buf.glyph_infos, buf.glyph_positions, strict=True)
    ]


def replace_shortcut_symbols(font: TTFont, source: TTFont, width: int) -> None:
    """等比缩放 JuliaMono 的快捷键符号，保留半角进宽。"""
    cmap = font.getBestCmap()
    source_cmap = source.getBestCmap()
    source_glyphs = source.getGlyphSet()
    glyf = font["glyf"]
    for char in SHORTCUT_SYMBOLS:
        glyph_name = cmap[ord(char)]
        outline = DecomposingRecordingPen(source_glyphs)
        source_glyphs[source_cmap[ord(char)]].draw(outline)
        bounds = BoundsPen(None)
        outline.replay(bounds)
        left, bottom, right, top = bounds.bounds
        # Command 略向左移，为后接字母保留右侧空隙。
        max_width = width * (0.82 if char == "⌘" else 0.84)
        max_height = width * (1.14 if char in "⇧⇪" else 1)
        scale = min(max_width / (right - left), max_height / (top - bottom))
        center_x = width * (0.432 if char == "⌘" else 0.5)
        center_y = width * 0.69
        outline_pen = TTGlyphPen(None)
        outline.replay(
            TransformPen(
                outline_pen,
                (
                    scale,
                    0,
                    0,
                    scale,
                    center_x - scale * (left + right) / 2,
                    center_y - scale * (bottom + top) / 2,
                ),
            )
        )
        replacement = outline_pen.glyph()
        replacement.recalcBounds(glyf)
        glyf[glyph_name] = replacement
        font["hmtx"][glyph_name] = (width, replacement.xMin)


def emoji_presentation(path: Path) -> set[int]:
    """只选择默认以 Emoji 显示的码位，保留能组成 Emoji 的普通文本字符。"""
    result = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        codes, _, prop = line.partition("#")[0].partition(";")
        if prop.strip() != "Emoji_Presentation":
            continue
        first, _, last = codes.strip().partition("..")
        result.update(range(int(first, 16), int(last or first, 16) + 1))
    if not result:
        raise ValueError("未找到 Emoji_Presentation 数据")
    return result


def verify(output: Path, latin: Path, target_width: int) -> None:
    """检查双格中文、单格西文和合并后的布局结果。"""
    with TTFont(output) as font, TTFont(latin) as source:
        cmap = font.getBestCmap()
        for char in " ABCabc0123":
            if font["hmtx"][cmap[ord(char)]][0] != target_width:
                raise ValueError(f"西文占宽异常：{char!r}")
        for char in "中文测试":
            if font["hmtx"][cmap[ord(char)]][0] != target_width * 2:
                raise ValueError(f"中文占宽异常：{char}")
        for char in SHORTCUT_SYMBOLS:
            glyph_name = cmap[ord(char)]
            advance, bearing = font["hmtx"][glyph_name]
            glyph = font["glyf"][glyph_name]
            if (
                advance != target_width
                or bearing != glyph.xMin
                or not (0 < glyph.xMin < glyph.xMax < target_width)
            ):
                raise ValueError(f"快捷键符号超出半角格：{char}")
        ligatures_changed = False
        for text in SHAPING_SAMPLES:
            ligatures_changed |= shape(
                latin, text, {"calt": True, "liga": True}
            ) != shape(latin, text, {"calt": False, "liga": False})
            for enabled in (True, False):
                features = {"calt": enabled, "liga": enabled, "dlig": enabled}
                before = shape(latin, text, features)
                after = shape(output, text, features)
                # 合并会重新分配 glyph ID；比较真实轮廓、字符归属和定位。
                if [r[1:] for r in before] != [r[1:] for r in after]:
                    raise ValueError(f"合并改变了西文布局：{text!r}")
                for left, right in zip(before, after, strict=True):
                    a = source["glyf"][source.getGlyphName(left[0])]
                    b = font["glyf"][font.getGlyphName(right[0])]
                    if a.compile(source["glyf"]) != b.compile(font["glyf"]):
                        raise ValueError(f"合并改变了西文轮廓：{text!r}")
        if not ligatures_changed:
            raise ValueError("来源西文未在测试样例中触发连字，请检查来源字体")


def rename(
    font: TTFont,
    family: str,
    style: str,
    notices: dict[int, str],
    weight: int,
    build_id: str,
) -> None:
    """创建独立家族并保留来源声明。"""
    display_style = "Bold Italic" if style == "BoldItalic" else style
    ps_family = re.sub(r"[^A-Za-z0-9]", "", family) + build_id
    values = {
        1: family,
        2: display_style,
        3: f"{ps_family}-{style}",
        4: f"{family} {display_style}",
        5: f"Version 1.000; build {build_id}",
        6: f"{ps_family}-{style}",
        16: family,
        17: display_style,
        **notices,
    }
    font["name"].names = []
    for name_id, value in values.items():
        font["name"].setName(value, name_id, 3, 1, 0x409)
    bold = "Bold" in style
    italic = "Italic" in style
    font["OS/2"].usWeightClass = weight
    font["OS/2"].fsSelection = (
        (1 if italic else 0)
        | (32 if bold else 0)
        | (64 if not bold and not italic else 0)
    )
    font["head"].macStyle = (1 if bold else 0) | (2 if italic else 0)


def copy_line_metrics(font: TTFont, metrics, os2) -> None:
    """让主字体沿用更纱的行高。"""
    for attr in ("ascent", "descent", "lineGap"):
        setattr(font["hhea"], attr, getattr(metrics, attr))
    for attr in (
        "sTypoAscender",
        "sTypoDescender",
        "sTypoLineGap",
        "usWinAscent",
        "usWinDescent",
    ):
        setattr(font["OS/2"], attr, getattr(os2, attr))


def pack_collection(directory: Path, reports: list[dict], family: str) -> dict:
    """把分包字体封装为单个 TTC，逐面回读核对名称和字符归属。"""
    path = directory / (re.sub("[^A-Za-z0-9]", "", family) + ".ttc")
    with TTCollection() as collection:
        for report in reports:
            collection.fonts.append(
                TTFont(directory / report["file"], recalcTimestamp=False)
            )
        collection.save(path, shareTables=True)
        with TTCollection(path, lazy=True) as saved:
            for original, face in zip(collection.fonts, saved.fonts, strict=True):
                if (
                    original["name"].getDebugName(6) != face["name"].getDebugName(6)
                    or original.getBestCmap() != face.getBestCmap()
                ):
                    raise ValueError("TTC 字体名称或映射不一致")
    return {"file": path.name, "blake3": digest(path)}


def split_faces(
    latin,
    symbols,
    cjk,
    selected,
    emoji,
    factor,
    family,
    style,
    build_id,
    staging,
    icon_font,
):
    """按来源拆分互斥的字符集合，保留连字依赖并回读验证映射。"""
    shortcuts = set(map(ord, SHORTCUT_SYMBOLS))
    # 已发布的字符优先沿用原来源。未覆盖的私用区冲突优先使用 Nerd Fonts。
    cjk_points = set(cjk.getBestCmap())
    latin_points = set(latin.getBestCmap())
    symbol_points = set(symbols.getBestCmap())
    western = (selected | (latin_points - cjk_points)) - emoji - shortcuts
    remaining = cjk_points - western - shortcuts - emoji
    occupied = western | remaining | shortcuts | emoji
    icons = set(icon_font.getBestCmap()) - {0, 32, 160} if icon_font else set()
    icon_points = icons - occupied
    extended = shortcuts | (symbol_points - occupied - icons)
    expected = (cjk_points | latin_points | symbol_points | icons) - emoji
    if (western | remaining | extended | icon_points) != expected:
        raise ValueError(f"{style} 字符分配不完整")
    layers = [
        ("Latin", latin, western),
        ("Symbols", symbols, extended),
        ("CJK", cjk, remaining),
    ]
    if icon_points:
        layers.append(("Icons", icon_font, icon_points))
    reports = []
    for suffix, font, points in layers:
        name = f"{family} {suffix}"
        notices = {
            key: value
            for key in (0, 13, 14)
            if (value := font["name"].getDebugName(key))
        }
        subset_font(font, points)
        # 字形别名可能让子集保留额外映射，按分配表收紧，避免截走后层字符。
        for table in font["cmap"].tables:
            if table.isUnicode():
                for cp in table.cmap.keys() - points:
                    del table.cmap[cp]
        if font is latin:
            fit_sidebearings(font, factor)
            copy_line_metrics(font, cjk["hhea"], cjk["OS/2"])
        elif font is symbols:
            source = copy.deepcopy(font)
            scale_upem(font, cjk["head"].unitsPerEm)
            copy_line_metrics(font, cjk["hhea"], cjk["OS/2"])
            replace_shortcut_symbols(
                font, source, cjk["hmtx"][cjk.getBestCmap()[ord("A")]][0]
            )
        rename(font, name, style, notices, latin["OS/2"].usWeightClass, build_id)
        font.recalcTimestamp = False
        font["post"].isFixedPitch = 1
        output = staging / (re.sub("[^A-Za-z0-9]", "", name) + f"-{style}.ttf")
        font.save(output)
        with TTFont(output) as saved:
            if set(saved.getBestCmap()) != points:
                raise ValueError(
                    f"{name} {style} 字符集合不匹配 {sorted(set(saved.getBestCmap()) ^ points)[:15]}"
                )
            reports.append(
                {
                    "family": name,
                    "codepoints": len(points),
                    "style": style,
                    "file": output.name,
                    "glyphs": saved["maxp"].numGlyphs,
                    "blake3": digest(output),
                }
            )
    return reports


@app.command()
def main(
    sarasa: Annotated[
        Path,
        typer.Option(
            exists=True,
            dir_okay=False,
            readable=True,
            help="更纱 SuperTTC；按 PostScript 名称查找 Term SC 四个样式。",
        ),
    ],
    lilex_dir: Annotated[
        Path,
        typer.Option(
            exists=True,
            file_okay=False,
            readable=True,
            help="含 Lilex-{Regular,Bold,Italic,BoldItalic}.ttf 的目录。",
        ),
    ],
    juliamono_dir: Annotated[
        Path,
        typer.Option(
            exists=True, file_okay=False, readable=True, help="JuliaMono TTF 目录。"
        ),
    ],
    emoji_data: Annotated[
        Path,
        typer.Option(
            exists=True,
            dir_okay=False,
            readable=True,
            help="Unicode 官方 emoji-data.txt。",
        ),
    ],
    output_dir: Annotated[
        Path, typer.Option(file_okay=False, help="输出目录；必须不存在，避免覆盖。")
    ],
    family: Annotated[
        str, typer.Option(help="固定家族名（含 ASCII 字母）；更新无需修改 Ghostty。")
    ] = "DCjanus Mono SC",
    nerd_font: Annotated[
        Path | None,
        typer.Option(
            exists=True,
            dir_okay=False,
            help="分包版可选的 SymbolsNerdFontMono-Regular.ttf。",
        ),
    ] = None,
    split: Annotated[
        bool, typer.Option("--split", help="拆分为 Latin、Symbols、CJK 三个回退家族。")
    ] = False,
    install_dir: Annotated[
        Path | None,
        typer.Option(
            file_okay=False, help="可选安装目录；覆盖同家族同样式文件，默认仅生成。"
        ),
    ] = None,
) -> None:
    """合并 Lilex、更纱和 JuliaMono，保留中文、框线及编程连字。

    默认生成四个静态 TTF，--split 为每个来源生成独立家族。
    家族名和文件名固定；内部标识随构建变化，不修改 Ghostty 配置。
    """
    if output_dir.exists():
        raise typer.BadParameter(
            "输出目录已存在，请换一个目录", param_hint="--output-dir"
        )
    if not re.search(r"[A-Za-z]", family) or len(family) > 40:
        raise typer.BadParameter(
            "家族名需包含 ASCII 字母，且不超过 40 字符", param_hint="--family"
        )
    if nerd_font and not split:
        raise typer.BadParameter("仅 --split 支持图标字体", param_hint="--nerd-font")
    paths = {style: lilex_dir / f"Lilex-{style}.ttf" for style in STYLES}
    symbol_paths = {
        style: juliamono_dir
        / f"JuliaMono-{'RegularItalic' if style == 'Italic' else style}.ttf"
        for style in STYLES
    }
    for option, source_paths in (
        ("--lilex-dir", paths),
        ("--juliamono-dir", symbol_paths),
    ):
        for path in source_paths.values():
            if not path.is_file():
                raise typer.BadParameter(f"缺少 {path.name}", param_hint=option)
    emoji = emoji_presentation(emoji_data)
    provenance = {
        "sources": [
            {"file": path.name, "blake3": digest(path)}
            for path in [sarasa, *paths.values(), *symbol_paths.values(), emoji_data]
        ],
        "converter": digest(Path(__file__)),
        "dependencies": {name: version(name) for name in ("fonttools", "uharfbuzz")},
        "family_base": family,
    }
    if nerd_font:
        provenance["sources"].append(
            {"file": nerd_font.name, "blake3": digest(nerd_font)}
        )
    build_id = blake3(json.dumps(provenance, sort_keys=True).encode()).hexdigest()[:12]
    collection = TTCollection(sarasa, lazy=True)
    faces = {}
    for face in collection.fonts:
        ps_name = face["name"].getDebugName(6)
        if ps_name in STYLES.values():
            if ps_name in faces:
                raise ValueError(f"重复的来源样式：{ps_name}")
            faces[ps_name] = face
    if set(faces) != set(STYLES.values()):
        raise typer.BadParameter(
            "TTC 不包含完整 Sarasa Term SC 四个样式", param_hint="--sarasa"
        )
    reports = []
    with TemporaryDirectory(prefix="terminal-font-merge-") as temp:
        staging = Path(temp)
        for style, ps_name in STYLES.items():
            console.print(f"处理 {style}…")
            cjk = faces[ps_name]
            latin = TTFont(paths[style])
            weight = latin["OS/2"].usWeightClass
            if cjk["head"].unitsPerEm != latin["head"].unitsPerEm:
                raise ValueError("来源字体 UPEM 不同，当前不支持")
            width = cjk["hmtx"][cjk.getBestCmap()[ord("A")]][0]
            original_width = latin["hmtx"][latin.getBestCmap()[ord("A")]][0]
            factor = width / original_width
            selected = {
                cp
                for cp in latin.getBestCmap()
                if any(start <= cp <= end for start, end in LATIN_RANGES)
            }
            with TTFont(symbol_paths[style]) as symbols:
                if split:
                    reports.extend(
                        split_faces(
                            latin,
                            symbols,
                            cjk,
                            selected,
                            emoji,
                            factor,
                            family,
                            style,
                            build_id,
                            staging,
                            TTFont(nerd_font) if nerd_font else None,
                        )
                    )
                    latin.close()
                    continue
                replace_shortcut_symbols(cjk, symbols, width)
                symbol_notices = {
                    n: symbols["name"].getDebugName(n) for n in (0, 13, 14)
                }
            notices = {
                name_id: "\n\n".join(
                    filter(
                        None,
                        (
                            cjk["name"].getDebugName(name_id),
                            latin["name"].getDebugName(name_id),
                            symbol_notices[name_id],
                        ),
                    )
                )
                for name_id in (0, 13, 14)
            }
            metrics = copy.deepcopy(cjk["hhea"])
            os2 = copy.deepcopy(cjk["OS/2"])
            subset_font(cjk, set(cjk.getBestCmap()) - selected)
            subset_font(latin, selected)
            fit_counts = fit_sidebearings(latin, factor)
            # Lilex 直立样式有竖排表，斜体没有。终端不使用竖排，统一移除，
            # 避免 Merger 无法合并缺失一侧的 vhea/vmtx。
            for font in (cjk, latin):
                for tag in ("vhea", "vmtx", "VORG"):
                    if tag in font:
                        del font[tag]
            cjk_path, latin_path = staging / "cjk.ttf", staging / "latin.ttf"
            cjk.recalcTimestamp = latin.recalcTimestamp = False
            cjk.save(cjk_path)
            latin.save(latin_path)
            merged = Merger().merge([str(cjk_path), str(latin_path)])
            copy_line_metrics(merged, metrics, os2)
            merged["post"].italicAngle = latin["post"].italicAngle
            merged.recalcTimestamp = False
            merged["head"].created = cjk["head"].created
            merged["head"].modified = max(cjk["head"].modified, latin["head"].modified)
            merged["post"].isFixedPitch = 1
            # 合并后只移除字符映射，保留字形 ID、轮廓和布局引用。
            # 内嵌 sbix 的兼容性问题见 docs/terminal-fonts.md「为什么不内嵌彩色 Emoji」。
            fallback = emoji.intersection(merged.getBestCmap())
            for table in merged["cmap"].tables:
                if table.isUnicode():
                    for cp in fallback:
                        table.cmap.pop(cp, None)
            rename(merged, family, style, notices, weight, build_id)
            filename = f"{re.sub(r'[^A-Za-z0-9]', '', family)}-{style}.ttf"
            output = staging / filename
            merged.save(output)
            verify(output, latin_path, width)
            reports.append(
                {
                    "style": style,
                    "file": filename,
                    "latin_source": paths[style].name,
                    "shortcut_source": symbol_paths[style].name,
                    "latin_weight": weight,
                    "advance_scale": factor,
                    "fit_mode": "tight",
                    "fit_counts": fit_counts,
                    "latin_width": width,
                    "cjk_width": width * 2,
                    "emoji_fallback": [f"U+{cp:04X}" for cp in sorted(fallback)],
                    "glyphs": merged["maxp"].numGlyphs,
                    "blake3": digest(output),
                    "validation": "widths, outlines and HarfBuzz shaping passed",
                }
            )
            merged.close()
            latin.close()
        output_dir.mkdir(parents=True)
        for report in reports:
            (output_dir / report["file"]).write_bytes(
                (staging / report["file"]).read_bytes()
            )
        if split:
            provenance["collection"] = pack_collection(output_dir, reports, family)
        (output_dir / "build-report.json").write_text(
            json.dumps(
                {
                    "family": family,
                    "build_id": build_id,
                    "faces": reports,
                    **provenance,
                    "notes": "按配置文件顺序回退，默认 Emoji 交给系统。"
                    if split
                    else "收紧西文侧边距；保留中文与行高；移除西文 hinting。",
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    licenses = Path(__file__).resolve().parents[1] / "licenses" / "terminal-fonts"
    for name in ("Lilex.txt", "Sarasa-Gothic.txt", "JuliaMono.txt", "Unicode.txt"):
        shutil.copyfile(licenses / name, output_dir / name)
    families = (
        [family + " " + suffix for suffix in ("Latin", "Symbols", "CJK")]
        if split
        else [family]
    )
    if nerd_font:
        families.append(f"{family} Icons")
        shutil.copyfile(licenses / "Nerd-Fonts.txt", output_dir / "Nerd-Fonts.txt")
    (output_dir / "ghostty.font.conf").write_text(
        '# 移除旧 font-codepoint-map 后使用。\nfont-family = ""\n'
        + "".join(f'font-family = "{name}"\n' for name in families),
        encoding="utf-8",
    )
    collection.close()
    if install_dir is not None:
        install_fonts(output_dir, install_dir)
    console.print(f"已输出并验证：{output_dir}")


if __name__ == "__main__":
    app()
