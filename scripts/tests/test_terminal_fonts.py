"""字体网格、合并布局和上游检查的契约测试。"""

import json

import pytest
from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTCollection, TTFont
from rich.text import Text
from typer.testing import CliRunner

from scripts import merge_terminal_fonts as merge
from scripts import terminal_font_sources as sources


def fixture_font(style: str, latin: bool) -> TTFont:
    """建立含宽字形、中文、连字和附加符锚点的最小来源。"""
    characters = set(
        "".join(merge.SHAPING_SAMPLES)
        + "中文测试á✅❌⚠✔📦🚀⭐"
        + merge.SHORTCUT_SYMBOLS
    )
    cmap = {ord(char): f"u{ord(char):04X}" for char in sorted(characters)}
    names = [".notdef", *cmap.values(), "arrow"]
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder(names)
    builder.setupCharacterMap(cmap)
    glyphs, metrics = {}, {}
    for name in names:
        width = 1200 if name == "arrow" else (600 if latin else 500)
        if name in [cmap[ord(char)] for char in "中文测试"]:
            width = 1000
        if name == cmap[0x301]:
            width = 0
        pen = TTGlyphPen(None)
        if name != cmap[ord(" ")]:
            ink = 540 if name == cmap[ord("A")] else 400
            pen.moveTo((50, 0))
            pen.lineTo((50 + ink, 0))
            pen.lineTo((50 + ink, 700))
            pen.lineTo((50, 700))
            pen.closePath()
        glyphs[name] = pen.glyph()
        metrics[name] = (width, 50)
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics(metrics)
    builder.setupHorizontalHeader(ascent=965, descent=-215, lineGap=70)
    ps = f"Lilex-{style}" if latin else merge.STYLES[style]
    builder.setupNameTable({"familyName": ps, "styleName": style, "psName": ps})
    builder.setupOS2(
        sTypoAscender=965, sTypoDescender=-215, usWinAscent=965, usWinDescent=215
    )
    builder.setupPost()
    builder.setupMaxp()
    addOpenTypeFeaturesFromString(
        builder.font,
        f"""
        feature calt {{ sub {cmap[ord("-")]} {cmap[ord(">")]} by arrow; }} calt;
        markClass {cmap[0x301]} <anchor 0 700> @TOP;
        feature mark {{ pos base {cmap[ord("a")]} <anchor 300 700> mark @TOP; }} mark;
    """,
    )
    builder.font.recalcTimestamp = False
    builder.font["head"].created = builder.font["head"].modified = 3800000000
    return builder.font


def bounds(font: TTFont, char: str) -> tuple:
    """读取真实轮廓边界。"""
    glyphs = font.getGlyphSet()
    pen = BoundsPen(glyphs)
    glyphs[font.getBestCmap()[ord(char)]].draw(pen)
    return pen.bounds


def test_sidebearings_preserve_height_and_fill_grid():
    font = fixture_font("Regular", True)
    before = bounds(font, "M")
    counts = merge.fit_sidebearings(font, 5 / 6)
    after = bounds(font, "M")
    assert after[2] - after[0] == before[2] - before[0] == 400
    assert after[1::2] == before[1::2]
    assert bounds(font, "A") == (10, 0, 490, 700)
    assert font["hmtx"][font.getBestCmap()[ord("A")]][0] == 500
    assert font["hmtx"]["arrow"][0] == 1000
    assert counts["ligature_uniform"] > 0
    anchor = (
        font["GPOS"]
        .table.LookupList.Lookup[0]
        .SubTable[0]
        .BaseArray.BaseRecord[0]
        .BaseAnchor[0]
    )
    assert anchor.XCoordinate == 300


@pytest.fixture
def font_sources(tmp_path):
    """构造两种构建模式共用的来源。"""
    latin_dir = tmp_path / "latin"
    latin_dir.mkdir()
    symbol_dir = tmp_path / "symbols"
    symbol_dir.mkdir()
    collection = TTCollection()
    collection.fonts = []
    for style in merge.STYLES:
        fixture_font(style, True).save(latin_dir / f"Lilex-{style}.ttf")
        collection.fonts.append(fixture_font(style, False))
        symbol_style = "RegularItalic" if style == "Italic" else style
        fixture_font(style, True).save(symbol_dir / f"JuliaMono-{symbol_style}.ttf")
    sarasa = tmp_path / "Sarasa-SuperTTC.ttc"
    collection.save(sarasa)
    data = tmp_path / "emoji-data.txt"
    data.write_text("""# Unicode fixture
2705 ; Emoji_Presentation # check
274C ; Emoji_Presentation
1F4E6..1F680 ; Emoji_Presentation # inclusive
26A0 ; Emoji
2714 ; Emoji
0030..0039 ; Emoji
""")
    return sarasa, latin_dir, symbol_dir, data


@pytest.mark.parametrize("with_icons", [False, True])
def test_split_families(tmp_path, font_sources, with_icons):
    """验证分包家族四种样式的覆盖、回退顺序及 Emoji 排除。"""
    sarasa, latin_dir, symbol_dir, data = font_sources
    output = tmp_path / "split"
    icon_path = tmp_path / "icons.ttf"
    icon = fixture_font("Regular", True)
    for table in icon["cmap"].tables:
        table.cmap[0xE001] = table.cmap[ord("A")]
    icon.save(icon_path)
    for path in symbol_dir.glob("*.ttf"):
        with TTFont(path) as symbols:
            for table in symbols["cmap"].tables:
                table.cmap[0xE001] = table.cmap[ord("A")]
                table.cmap[0xE002] = table.cmap[ord("M")]
            symbols.save(path)
    result = CliRunner().invoke(
        merge.app,
        [
            "--split",
            *(["--nerd-font", str(icon_path)] if with_icons else []),
            "--sarasa",
            str(sarasa),
            "--lilex-dir",
            str(latin_dir),
            "--juliamono-dir",
            str(symbol_dir),
            "--emoji-data",
            str(data),
            "--output-dir",
            str(output),
        ],
    )
    assert result.exit_code == 0, result.output + str(result.exception)
    families = ["Latin", "Symbols", "CJK"]
    required_sets = ["A0", merge.SHORTCUT_SYMBOLS + "\ue002", "中文"]
    if with_icons:
        families.append("Icons")
        required_sets.append("\ue001")
    else:
        required_sets[1] += "\ue001"
    report = json.loads((output / "build-report.json").read_text())
    path = output / "DCjanusMonoSC.ttc"
    assert report["collection"] == {"file": path.name, "blake3": merge.digest(path)}
    with TTCollection(path) as ttc:
        assert len(ttc.fonts) == len(families) * 4
        assert len({f["name"].getDebugName(6) for f in ttc.fonts}) == len(ttc.fonts)
    config = (output / "ghostty.font.conf").read_text().splitlines()
    assert config[2:] == [
        f'font-family = "DCjanus Mono SC {name}"' for name in families
    ]
    for style in merge.STYLES:
        coverage = set()
        for suffix, required in zip(families, required_sets, strict=True):
            with TTFont(output / f"DCjanusMonoSC{suffix}-{style}.ttf") as font:
                points = set(font.getBestCmap())
                assert set(map(ord, required)) <= points
                assert points.isdisjoint(coverage)
                coverage.update(points)
        assert coverage.isdisjoint(map(ord, "✅❌📦🚀"))


def test_build_repeatable_and_install_conflict(tmp_path, font_sources):
    """检查合并版构建可复现性及安装冲突处理。"""
    sarasa, latin_dir, symbol_dir, data = font_sources
    outputs = [tmp_path / "first", tmp_path / "second"]
    for output in outputs:
        result = CliRunner().invoke(
            merge.app,
            [
                "--sarasa",
                str(sarasa),
                "--lilex-dir",
                str(latin_dir),
                "--emoji-data",
                str(data),
                "--juliamono-dir",
                str(symbol_dir),
                "--output-dir",
                str(output),
            ],
        )
        assert result.exit_code == 0, result.output + str(result.exception)
    reports = [
        json.loads((output / "build-report.json").read_text()) for output in outputs
    ]
    assert reports[0] == reports[1]
    assert len(reports[0]["faces"]) == 4
    assert (outputs[0] / "Unicode.txt").is_file()
    for face in reports[0]["faces"]:
        assert face["emoji_fallback"] == ["U+2705", "U+274C", "U+1F4E6", "U+1F680"]
        assert (outputs[0] / face["file"]).read_bytes() == (
            outputs[1] / face["file"]
        ).read_bytes()
        with TTFont(outputs[0] / face["file"]) as font:
            assert (
                font["name"].getDebugName(1)
                == reports[0]["family"]
                == "DCjanus Mono SC"
            )
            assert reports[0]["build_id"] in font["name"].getDebugName(6)
            assert font["hmtx"][font.getBestCmap()[ord("中")]][0] == 1000
            for table in font["cmap"].tables:
                if table.isUnicode():
                    assert not set(map(ord, "✅❌📦🚀")).intersection(table.cmap)
            assert set(map(ord, "⚠✔⭐0123456789")) <= font.getBestCmap().keys()
            assert not {"sbix", "CBDT", "CBLC"}.intersection(font.keys())
            for char in merge.SHORTCUT_SYMBOLS:
                glyph_name = font.getBestCmap()[ord(char)]
                left, bottom, right, top = bounds(font, char)
                assert font["hmtx"][glyph_name] == (500, left)
                assert 0 < left < right < 500
                assert top - bottom == (570 if char in "⇧⇪" else 500)
    for name in ("Lilex.txt", "Sarasa-Gothic.txt", "JuliaMono.txt"):
        assert "open font license" in (outputs[0] / name).read_text().lower()
    assert reports[0]["family"] in (outputs[0] / "ghostty.font.conf").read_text()
    installed = tmp_path / "installed"
    merge.install_fonts(outputs[0], installed)
    merge.install_fonts(outputs[0], installed)
    target = next(installed.glob("*.ttf"))
    source = outputs[0] / target.name
    with TTFont(source) as updated:
        updated["name"].setName("Version 1.001", 5, 3, 1, 0x409)
        updated.save(source)
    merge.install_fonts(outputs[0], installed)
    assert target.read_bytes() == source.read_bytes()
    target.write_bytes(b"different")
    with pytest.raises(ValueError, match="拒绝覆盖"):
        merge.install_fonts(outputs[0], installed)
    result = CliRunner().invoke(
        merge.app,
        [
            "--sarasa",
            str(sarasa),
            "--lilex-dir",
            str(latin_dir),
            "--juliamono-dir",
            str(symbol_dir),
            "--emoji-data",
            str(data),
            "--output-dir",
            str(outputs[0]),
        ],
    )
    assert result.exit_code != 0


def test_upstream_change_and_lookup_failure(monkeypatch):
    def lookup(font, latest=False):
        if latest:
            return {"id": font["observed_latest"], "tag_name": "smaller-number"}
        return {
            "assets": [{"name": font["asset"], "digest": "sha256:" + font["sha256"]}]
        }

    monkeypatch.setattr(sources, "release", lookup)
    assert CliRunner().invoke(sources.app, ["check"]).exit_code == 0
    monkeypatch.setattr(
        sources,
        "release",
        lambda font, latest=False: (
            {"id": 0, "tag_name": "new"} if latest else lookup(font)
        ),
    )
    result = CliRunner().invoke(sources.app, ["check"])
    assert result.exit_code == 1 and "发现新发布" in result.output
    monkeypatch.setattr(
        sources,
        "release",
        lambda *args, **kwargs: (_ for _ in ()).throw(OSError("unavailable")),
    )
    assert CliRunner().invoke(sources.app, ["check"]).exit_code == 1
    font = sources.load_manifest(sources.DEFAULT_MANIFEST)[0]
    with pytest.raises(ValueError, match="摘要发生变化"):
        sources.approved_asset(
            font, {"assets": [{"name": font["asset"], "digest": "wrong"}]}
        )


def test_cli_help_and_invalid_paths():
    for app, args in ((merge.app, ["--help"]), (sources.app, ["fetch", "--help"])):
        result = CliRunner().invoke(app, args, env={"FORCE_COLOR": "1"})
        assert "--output-dir" in Text.from_ansi(result.output).plain
    assert (
        CliRunner().invoke(merge.app, ["--sarasa", "/missing/font.ttc"]).exit_code != 0
    )


@pytest.mark.parametrize("split", [False, True])
def test_fetch_checks_bytes_and_extracts_only_selected_members(
    tmp_path, monkeypatch, split
):
    """验证两种模式的固定来源下载与成员白名单。"""
    import hashlib
    import io
    import tomllib
    import zipfile

    fonts = sources.load_manifest(sources.DEFAULT_MANIFEST)
    data = b"2705 ; Emoji_Presentation"
    archives = {"emoji-data.txt": data}
    manifest = tmp_path / "test.toml"
    manifest.write_text(
        f'[emoji]\nunicode = "16.0.0"\nsha256 = "{hashlib.sha256(data).hexdigest()}"\n'
    )
    args = ["fetch", "--manifest", str(manifest), "--output-dir"]
    if split:
        icons = tomllib.loads(sources.DEFAULT_MANIFEST.read_text())["icons"]
        fonts.append(icons)
        args.insert(1, "--split")
    for font in fonts:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            for member in font["members"]:
                archive.writestr(member, b"font fixture")
            archive.writestr("../../unexpected", b"excluded")
        archives[font["asset"]] = buffer.getvalue()
        font["sha256"] = hashlib.sha256(buffer.getvalue()).hexdigest()
    if split:
        with manifest.open("a") as stream:
            stream.write("[icons]\n")
            for key, value in icons.items():
                stream.write(f"{key} = {json.dumps(value)}\n")
    monkeypatch.setattr(sources, "load_manifest", lambda path: fonts[:3])
    monkeypatch.setattr(
        sources,
        "release",
        lambda font: {
            "assets": [
                {
                    "name": font["asset"],
                    "digest": "sha256:" + font["sha256"],
                    "browser_download_url": f"https://github.com/{font['repository']}/releases/download/{font['tag']}/{font['asset']}",
                }
            ]
        },
    )
    monkeypatch.setattr(
        sources,
        "urlopen",
        lambda url, timeout: io.BytesIO(archives[url.rsplit("/", 1)[1]]),
    )
    output = tmp_path / "sources"
    result = CliRunner().invoke(sources.app, [*args, str(output)])
    assert result.exit_code == 0, result.exception
    assert (output / "lilex/Lilex-Regular.ttf").read_bytes() == b"font fixture"
    assert (output / "nerd-fonts/SymbolsNerdFontMono-Regular.ttf").is_file() == split
    assert not (tmp_path / "unexpected").exists()
    assert CliRunner().invoke(sources.app, [*args, str(output)]).exit_code != 0
    assert (output / "emoji-data.txt").read_bytes() == data
    archives["emoji-data.txt"] = b"corrupt"
    bad_data = tmp_path / "bad-data"
    result = CliRunner().invoke(sources.app, [*args, str(bad_data)])
    assert result.exit_code != 0
    assert not bad_data.exists()
    archives["emoji-data.txt"] = data
    archives[fonts[0]["asset"]] = b"corrupt"
    output = tmp_path / "bad"
    result = CliRunner().invoke(sources.app, [*args, str(output)])
    assert result.exit_code != 0
    assert not output.exists()


def test_ci_skips_unrelated_or_published_inputs(tmp_path, monkeypatch):
    import subprocess
    from urllib.error import HTTPError

    repository = sources.DEFAULT_MANIFEST.parent
    fingerprint = sources.input_id(repository)
    payload = {
        "draft": False,
        "body": f"<!-- terminal-font-inputs: {fingerprint} -->",
        "assets": [
            {"name": name, "state": "uploaded"}
            for name in ("terminal-fonts.zip", "terminal-fonts.tar.xz")
        ],
    }
    assert sources.release_is_current(payload, fingerprint)
    for asset in payload["assets"]:
        assert not sources.release_is_current(
            {**payload, "assets": [asset]}, fingerprint
        )
    assert not sources.release_is_current(payload, "different")
    assert not sources.release_is_current({**payload, "assets": []}, fingerprint)
    assert not sources.release_is_current({**payload, "draft": True}, fingerprint)
    output = tmp_path / "outputs"
    monkeypatch.setattr(sources, "release", lambda font: payload)
    result = CliRunner().invoke(sources.app, ["plan", "--github-output", str(output)])
    assert result.exit_code == 0, result.exception
    assert "build_required=false" in output.read_text()
    monkeypatch.setattr(
        sources,
        "release",
        lambda font: (_ for _ in ()).throw(HTTPError("url", 404, "missing", {}, None)),
    )
    result = CliRunner().invoke(sources.app, ["plan", "--github-output", str(output)])
    assert result.exit_code == 0
    assert output.read_text().endswith(f"build_required=true\ninput_id={fingerprint}\n")
    monkeypatch.setattr(
        sources,
        "release",
        lambda font: (_ for _ in ()).throw(
            HTTPError("url", 403, "rate limited", {}, None)
        ),
    )
    assert CliRunner().invoke(sources.app, ["plan"]).exit_code != 0
    monkeypatch.setattr(
        sources.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, "README.md\n", ""),
    )
    result = CliRunner().invoke(
        sources.app, ["plan", "--base", "a" * 40, "--head", "b" * 40]
    )
    assert result.exit_code == 0 and "跳过构建" in result.output
    monkeypatch.setattr(
        sources.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args, 0, "scripts/merge_terminal_fonts.py\n", ""
        ),
    )
    assert (
        CliRunner()
        .invoke(sources.app, ["plan", "--base", "a" * 40, "--head", "b" * 40])
        .exit_code
        != 0
    )
    assert CliRunner().invoke(sources.app, ["plan", "--base", "a" * 40]).exit_code != 0


def test_ci_input_fingerprint_changes_with_scripts(tmp_path):
    original = sources.input_id(sources.DEFAULT_MANIFEST.parent)
    for path in sources.build_inputs(sources.DEFAULT_MANIFEST.parent):
        relative = path.relative_to(sources.DEFAULT_MANIFEST.parent)
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(path.read_bytes())
    assert sources.input_id(tmp_path) == original
    (tmp_path / "scripts/merge_terminal_fonts.py").write_bytes(b"changed converter")
    assert sources.input_id(tmp_path) != original


def test_release_notes_use_bundled_source_versions(tmp_path):
    import zipfile

    manifest = """[[fonts]]
name = "sarasa"
repository = "be5invis/Sarasa-Gothic"
tag = "v9.8.7"

[[fonts]]
name = "lilex"
repository = "mishamyrt/Lilex"
tag = "2.777"

[emoji]
unicode = "16.0.0"
"""
    bundle = tmp_path / "terminal-fonts.zip"
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr("terminal-fonts.toml", manifest)
        archive.writestr(
            "build-report.json",
            json.dumps({"family": "DCjanus Mono SC", "build_id": "fixture-build"}),
        )
    output = tmp_path / "release.md"
    result = CliRunner().invoke(
        sources.app,
        [
            "notes",
            "--bundle",
            str(bundle),
            "--commit",
            "a" * 40,
            "--fingerprint",
            "b" * 64,
            "--output",
            str(output),
        ],
    )
    assert result.exit_code == 0, result.exception
    content = output.read_text()
    assert "## 上游来源" in content
    assert "16.0.0/ucd/emoji/emoji-data.txt" in content
    assert "github.com/mishamyrt/Lilex/releases/tag/2.777" in content
    assert "github.com/be5invis/Sarasa-Gothic/releases/tag/v9.8.7" in content
    assert 'font-family = "DCjanus Mono SC"' in content
    assert f"<!-- terminal-font-inputs: {'b' * 64} -->" in content
