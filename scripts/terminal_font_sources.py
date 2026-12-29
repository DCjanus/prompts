#!/usr/bin/env -S uv run --script
#
# /// script
# requires-python = ">=3.15"
# dependencies = [
#     "blake3>=1.0.12",
#     "rich>=15.0.0",
#     "typer>=0.30.3",
# ]
# ///


from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tomllib
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

import typer
from blake3 import blake3
from rich.console import Console

app = typer.Typer(add_completion=False, pretty_exceptions_show_locals=False)
console = Console()
DEFAULT_MANIFEST = Path(__file__).resolve().parents[1] / "terminal-fonts.toml"


def load_manifest(path: Path) -> list[dict]:
    """读取固定版本、下载摘要和上游检查基线。"""
    fonts = tomllib.loads(path.read_text())["fonts"]
    if {font["name"] for font in fonts} != {"sarasa", "lilex", "juliamono"} or len(
        fonts
    ) != 3:
        raise ValueError("清单必须包含且仅包含 sarasa、lilex 和 juliamono")
    for font in fonts:
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", font["repository"]):
            raise ValueError("无效 GitHub repository")
        if not re.fullmatch(r"[0-9a-f]{64}", font["sha256"]):
            raise ValueError("需要上游资产的 SHA-256 摘要")
        if not isinstance(font["observed_latest"], int):
            raise TypeError("observed_latest 必须是发布 ID")
    return fonts


def release(font: dict, latest: bool = False) -> dict:
    """读取 GitHub 发布；失败直接报错，避免误报未更新。"""
    suffix = "latest" if latest else "tags/" + quote(font["tag"], safe="")
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "terminal-fonts"}
    if token := os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    request = Request(
        f"https://api.github.com/repos/{font['repository']}/releases/{suffix}",
        headers=headers,
    )
    with urlopen(request, timeout=60) as response:  # noqa: S310
        return json.load(response)


def approved_asset(font: dict, payload: dict) -> dict:
    """验证固定发布的资产摘要，检测同版本附件被替换。"""
    assets = [asset for asset in payload["assets"] if asset["name"] == font["asset"]]
    if len(assets) != 1 or assets[0].get("digest") != "sha256:" + font["sha256"]:
        raise ValueError(f"{font['name']}: 固定资产缺失或摘要发生变化")
    return assets[0]


@app.command()
def check(
    manifest: Annotated[
        Path, typer.Option(exists=True, dir_okay=False, help="来源版本清单。")
    ] = DEFAULT_MANIFEST,
) -> None:
    """检查上游 latest 发布及固定资产；有变化或查询失败时退出非零。"""
    failures = []
    for font in load_manifest(manifest):
        try:
            latest = release(font, latest=True)
            approved_asset(font, release(font))
            if latest["id"] != font["observed_latest"]:
                raise ValueError(
                    f"发现新发布 {latest['tag_name']} (ID {latest['id']})；请人工验收后更新清单"
                )
            console.print(f"{font['name']}: 未发现新发布；构建版本 {font['tag']}")
        except (OSError, ValueError, KeyError) as error:
            failures.append(f"{font['name']}: {error}")
    for failure in failures:
        console.print(failure, style="red")
    if failures:
        raise typer.Exit(1)


def build_inputs(repository: Path) -> list[Path]:
    """列出会影响字体构建或随包分发的输入。"""
    return [
        repository / "scripts/merge_terminal_fonts.py",
        repository / "scripts/terminal_font_sources.py",
        repository / "terminal-fonts.toml",
        repository / ".github/workflows/terminal-fonts.yml",
        *sorted((repository / "licenses/terminal-fonts").glob("*.txt")),
    ]


def input_id(repository: Path) -> str:
    """按路径和内容计算构建输入指纹。"""
    hasher = blake3()
    for path in build_inputs(repository):
        name = path.relative_to(repository).as_posix().encode()
        content = path.read_bytes()
        for value in (name, content):
            hasher.update(len(value).to_bytes(8, "big"))
            hasher.update(value)
    return hasher.hexdigest()


def release_is_current(payload: dict, fingerprint: str) -> bool:
    """只有已发布、同时含 XZ 和 ZIP 字体包且构建输入一致的 release 才能复用。"""
    marker = f"<!-- terminal-font-inputs: {fingerprint} -->"
    return (
        payload.get("draft") is False
        and marker in (payload.get("body") or "")
        and {"terminal-fonts.zip", "terminal-fonts.tar.xz"}
        <= {
            asset.get("name")
            for asset in payload.get("assets", [])
            if asset.get("state") == "uploaded"
        }
    )


@app.command()
def plan(
    repository: Annotated[
        Path,
        typer.Option(exists=True, file_okay=False, help="仓库目录；默认脚本所在仓库。"),
    ] = DEFAULT_MANIFEST.parent,
    base: Annotated[
        str | None,
        typer.Option(help="PR base 的完整 commit SHA；须与 --head 同时提供。"),
    ] = None,
    head: Annotated[
        str | None,
        typer.Option(help="PR head 的完整 commit SHA；须与 --base 同时提供。"),
    ] = None,
    github_output: Annotated[
        Path | None,
        typer.Option(
            dir_okay=False,
            help="追加 build_required 与 input_id 到 GitHub Actions 输出文件。",
        ),
    ] = None,
) -> None:
    """决定是否构建；无相关 PR 变化或已有相同输入的 release 时跳过。

    默认读取固定字体 release；仅首次发布的 404 视为需要构建，其他查询失败报错。
    """
    if (base is None) != (head is None):
        raise typer.BadParameter("--base 与 --head 必须同时提供")
    repository = repository.resolve()
    fingerprint = input_id(repository)
    relevant = True
    if base is not None:
        if not all(re.fullmatch(r"[0-9a-f]{40}", value) for value in (base, head)):
            raise typer.BadParameter("--base 与 --head 必须是完整 commit SHA")
        changed = subprocess.run(
            ["git", "-C", str(repository), "diff", "--name-only", f"{base}...{head}"],
            check=True,
            text=True,
            capture_output=True,
        ).stdout.splitlines()
        inputs = {
            path.relative_to(repository).as_posix() for path in build_inputs(repository)
        }
        relevant = any(
            name in inputs or name.startswith("licenses/terminal-fonts/")
            for name in changed
        )
    required = relevant
    if relevant:
        try:
            payload = release(
                {"repository": "DCjanus/prompts", "tag": "terminal-fonts-latest"}
            )
            required = not release_is_current(payload, fingerprint)
        except HTTPError as error:
            if error.code != 404:
                raise
    values = f"build_required={str(required).lower()}\ninput_id={fingerprint}\n"
    if github_output is not None:
        with github_output.open("a") as output:
            output.write(values)
    console.print("需要构建字体" if required else "构建输入未变化，跳过构建及发布")
    console.print(f"构建输入：{fingerprint}")


@app.command()
def notes(
    bundle: Annotated[
        Path,
        typer.Option(
            exists=True,
            dir_okay=False,
            help="已构建的 terminal-fonts.zip；从包内读取来源版本。",
        ),
    ],
    commit: Annotated[str, typer.Option(help="生成本包的完整 Git commit SHA。")],
    fingerprint: Annotated[
        str, typer.Option(help="本包的构建输入指纹，用于避免重复发布。")
    ],
    output: Annotated[
        Path,
        typer.Option(dir_okay=False, help="写入中文 release 正文的 Markdown 文件。"),
    ],
) -> None:
    """根据实际构建包生成中文 release 说明及固定上游版本链接。"""
    if not re.fullmatch(r"[0-9a-f]{40}", commit) or not re.fullmatch(
        r"[0-9a-f]{64}", fingerprint
    ):
        raise typer.BadParameter("需要完整 commit SHA 和 64 位构建输入指纹")
    with zipfile.ZipFile(bundle) as archive:
        report = json.loads(archive.read("build-report.json"))
        manifest = tomllib.loads(archive.read("terminal-fonts.toml").decode())
        fonts = manifest["fonts"]
        if "icons" in manifest:
            fonts.append(manifest["icons"])
    lines = [
        f"{report['family']} 终端字体，包含 Regular、Bold、Italic、Bold Italic 四个样式。",
        "",
        "## 上游来源",
        "",
    ]
    labels = {
        "lilex": "Lilex",
        "sarasa": "更纱黑体 Sarasa Gothic",
        "juliamono": "JuliaMono",
        "nerd-fonts": "Nerd Fonts",
    }
    for font in fonts:
        url = f"https://github.com/{font['repository']}/releases/tag/{quote(font['tag'], safe='')}"
        lines.append(f"- {labels[font['name']]}：[{font['tag']}]({url})")
    if emoji := manifest.get("emoji"):
        version = emoji["unicode"]
        lines.append(
            f"- [Unicode {version} Emoji 属性](https://www.unicode.org/Public/{version}/ucd/emoji/emoji-data.txt)，默认彩色字符由系统回退字体显示。"
        )
    lines.extend(
        [
            "",
            "## 安装与更新",
            "",
            "优先下载 `terminal-fonts.tar.xz`，也可选用内容相同的 `terminal-fonts.zip`。包中包含四个 TTF、来源清单、构建报告、OFL 许可证和 Ghostty 配置片段。",
            "Rex 只需安装包内的 `DCjanusMonoSC.ttc`，按安装说明选择四个家族。",
            "",
            'macOS 将四个 TTF 覆盖安装到 `~/Library/Fonts/`。Ghostty 使用固定的 `font-family = "DCjanus Mono SC"`；更新后退出并重新启动，无需修改配置。',
            "",
            f"[完整安装与构建说明](https://github.com/DCjanus/prompts/blob/{commit}/docs/terminal-fonts.md)",
            "",
            "## 构建信息",
            "",
            f"- 字体构建标识：`{report['build_id']}`",
            f"- 构建提交：[{commit[:12]}](https://github.com/DCjanus/prompts/commit/{commit})",
            "",
            "此 release 固定使用 `terminal-fonts-latest` 标签；输入变化并成功构建后覆盖同名附件，不保留历史字体版本。",
            "",
            f"<!-- terminal-font-inputs: {fingerprint} -->",
            "",
        ]
    )
    output.write_text("\n".join(lines), encoding="utf-8")
    console.print(f"已生成中文 release 说明：{output}")


def download(url: str, path: Path, expected: str) -> None:
    hasher = hashlib.sha256()
    with urlopen(url, timeout=60) as response, path.open("wb") as target:  # noqa: S310
        while chunk := response.read(1024 * 1024):
            hasher.update(chunk)
            target.write(chunk)
    if hasher.hexdigest() != expected:
        raise ValueError(f"{path.name}: 下载校验失败")


@app.command()
def fetch(
    output_dir: Annotated[
        Path, typer.Option(file_okay=False, help="输出来源目录；必须不存在。")
    ],
    manifest: Annotated[
        Path, typer.Option(exists=True, dir_okay=False, help="来源版本清单。")
    ] = DEFAULT_MANIFEST,
    split: Annotated[
        bool, typer.Option("--split", help="同时下载分包版 Nerd Fonts 图标。")
    ] = False,
) -> None:
    """下载固定版本，校验 SHA-256，仅解包所需字体；不自动追随 latest。"""
    if output_dir.exists():
        raise typer.BadParameter("输出目录已存在", param_hint="--output-dir")
    fonts = load_manifest(manifest)
    if split:
        icons = tomllib.loads(manifest.read_text())["icons"]
        if (
            icons["name"] != "nerd-fonts"
            or icons["asset"] != "NerdFontsSymbolsOnly.zip"
            or icons["repository"] != "ryanoasis/nerd-fonts"
        ):
            raise ValueError("无效的 Nerd Fonts 来源")
        fonts = [*fonts, icons]
    with TemporaryDirectory(prefix="terminal-font-sources-") as temp:
        staging = Path(temp)
        for font in fonts:
            asset = approved_asset(font, release(font))
            url = asset["browser_download_url"]
            expected = f"https://github.com/{font['repository']}/releases/download/"
            if not url.startswith(expected):
                raise ValueError("资产不是预期的 GitHub 下载地址")
            archive = staging / font["asset"]
            console.print(f"下载 {font['name']} {font['tag']}…")
            download(url, archive, font["sha256"])
            directory = staging / font["name"]
            directory.mkdir()
            with zipfile.ZipFile(archive) as bundle:
                for member in font["members"]:
                    # 仅选择白名单成员并以 basename 写出，拒绝任意路径解包。
                    with (
                        bundle.open(member) as source,
                        (directory / Path(member).name).open("wb") as target,
                    ):
                        shutil.copyfileobj(source, target)
        emoji = tomllib.loads(manifest.read_text())["emoji"]
        version = quote(emoji["unicode"], safe="")
        data = staging / "emoji-data.txt"
        download(
            f"https://www.unicode.org/Public/{version}/ucd/emoji/emoji-data.txt",
            data,
            emoji["sha256"],
        )
        output_dir.mkdir(parents=True)
        shutil.copyfile(data, output_dir / data.name)
        for font in fonts:
            name = font["name"]
            shutil.copytree(staging / name, output_dir / name)
        shutil.copyfile(manifest, output_dir / "terminal-fonts.toml")
    console.print(f"已校验并输出：{output_dir}")


if __name__ == "__main__":
    app()
