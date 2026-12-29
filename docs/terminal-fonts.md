# DCjanus Mono SC 终端字体

将 Lilex 的西文字形与更纱 Term SC 的中文、框线合并为单一字体，并使用 JuliaMono 的 `⇧⌘⇪⌫⌦`，包含 Regular、Bold、Italic、Bold Italic 四个样式。Ghostty 无需 `font-codepoint-map`，常规、粗体及斜体直接选择同一家族中的对应样式。

## 为什么要合并字体

我希望同时使用 Lilex 的西文字形和更纱 Term SC 的中文与框线，并让普通、粗体、斜体和粗斜体保持一致。Zed 虽然支持后备字体，但不能按字符范围指定字体；相关的 [symbol map 功能请求](https://github.com/zed-industries/zed/issues/4979)仍未实现。Ghostty 的 `font-codepoint-map` 可以指定范围，但[映射字符不会根据文本样式选择对应的字体样式](https://github.com/ghostty-org/ghostty/blob/main/src/font/CodepointResolver.zig)，因此粗体或斜体可能无法正常显示。

将三套字体合并为一个包含四种样式的字体家族后，编辑器和终端可以直接选择这个家族，无需依赖字符映射来组合字形。

## 下载与安装

从 [固定字体 release](https://github.com/DCjanus/prompts/releases/tag/terminal-fonts-latest) 下载 `terminal-fonts.tar.xz`，使用 `tar -xf terminal-fonts.tar.xz` 解压。旧版工具可以继续下载内容相同的 `terminal-fonts.zip`。解压后将四个 `.ttf` 安装到 macOS 的 `~/Library/Fonts/`；其他系统按其字体安装方式处理。压缩包还包含来源清单、构建报告、三份 OFL 许可证、Unicode 数据许可和 `ghostty.font.conf`。

备份 Ghostty 配置，移除现有 `font-family`、`font-family-bold`、`font-family-italic`、`font-family-bold-italic` 和所有 `font-codepoint-map`，再加入包内 `ghostty.font.conf` 的内容。保留主题等其他设置。重载配置后新建窗口；未发现新字体时退出并重新启动 Ghostty。

家族名固定为 `DCjanus Mono SC`，文件名也固定。更新时覆盖四个 `.ttf`，退出并重新启动 Ghostty；无需修改配置。构建指纹保留在内部 PostScript 名称、唯一标识与报告中，让新字体具有不同的内部身份；正在运行的 Ghostty 仍可能持有旧字体，因此需要重启。不要删除来源字体或其他家族。

## 本地构建

需要 [uv](https://github.com/astral-sh/uv)，脚本自动管理 Python 与依赖。仓库不存储字体二进制文件。

```sh
./scripts/terminal_font_sources.py check
./scripts/terminal_font_sources.py fetch --output-dir /tmp/font-sources
./scripts/merge_terminal_fonts.py \
  --sarasa /tmp/font-sources/sarasa/Sarasa-SuperTTC.ttc \
  --lilex-dir /tmp/font-sources/lilex \
  --juliamono-dir /tmp/font-sources/juliamono \
  --emoji-data /tmp/font-sources/emoji-data.txt \
  --output-dir /tmp/terminal-fonts \
  --install-dir "$HOME/Library/Fonts"
```

来源和产物目录必须不存在。`--install-dir` 可省略；指定后覆盖同家族、同样式的文件，拒绝覆盖无关或无效字体；先校验再逐文件原子替换。不自动修改 Ghostty。`--family` 可指定独立家族基础名，默认 `DCjanus Mono SC`，家族与文件名保持固定，内部标识包含由来源、转换脚本和布局库版本计算出的 BLAKE3 构建指纹。

## 在 macOS Rex 中试用分包版

分包版把字符归属写进字体的 Unicode 映射。同一样式下每个码位只在一个家族中出现，Rex 无需配置码位范围。固定 release 同时提供合并版和分包版，两个版本可以同时安装。

```sh
./scripts/terminal_font_sources.py fetch --split --output-dir /tmp/split-sources
./scripts/merge_terminal_fonts.py --split \
  --sarasa /tmp/split-sources/sarasa/Sarasa-SuperTTC.ttc \
  --lilex-dir /tmp/split-sources/lilex \
  --juliamono-dir /tmp/split-sources/juliamono \
  --nerd-font /tmp/split-sources/nerd-fonts/SymbolsNerdFontMono-Regular.ttf \
  --emoji-data /tmp/split-sources/emoji-data.txt \
  --output-dir /tmp/split-fonts
```

从发布包或上述输出目录只安装 `DCjanusMonoSC.ttc`，不要同时安装分包目录中的单独 TTF。在 Rex 的 Settings → Terminal 中将主字体设为 `DCjanus Mono SC Latin`（Lilex），在 Advanced Font Settings → Fallback fonts 中依次添加以下家族。

1. `DCjanus Mono SC Symbols` 提供 JuliaMono 的 `⇧⌘⇪⌫⌦` 及其余来源未覆盖的字符。
2. `DCjanus Mono SC CJK` 提供更纱 Term SC 的中文、框线及原有符号，保留可选的双格替代特性 `WWID`。
3. `DCjanus Mono SC Icons` 补齐 [Nerd Fonts](https://github.com/ryanoasis/nerd-fonts) 图标。四个样式沿用同一套 Mono Regular 轮廓。来源与许可见 [Nerd-Fonts.txt](../licenses/terminal-fonts/Nerd-Fonts.txt)。

保留合并版的字符归属，新增的 Nerd Fonts 与 JuliaMono 重叠码位优先使用图标。省略 `--nerd-font` 时生成前三个家族，重叠部分回归 JuliaMono。默认 Emoji 交给系统。

macOS Rex 实测，显式添加 Apple Color Emoji 和让系统自动回退的样例效果一致。用 Noto 位图生成独立的 `sbix` 测试字体时，Core Text 可绘制的 ✅❌🚀📦 等字符在 Rex 后备列表中会占位但留白。遇到空白先移除第三方彩色后备字体。要恢复合并版，选回 `DCjanus Mono SC` 并恢复原后备列表。

## Emoji 回退

字体不内嵌彩色位图。构建时读取 Unicode 官方 `emoji-data.txt`，从四个样式的字符映射中移除具有 `Emoji_Presentation` 属性的码位，如 ✅ 和 ❌。每个样式实际移除的码位列在 `build-report.json` 的 `emoji_fallback` 中。数字、标点及 ✓、⚠、⚙ 等默认文本符号保留原映射。

终端需要可用的 Emoji 回退字体。在 macOS 上通常由 Apple Color Emoji 显示，其他系统的样式可能不同。带变体选择符的序列（如 ⚠️）由应用和系统排版引擎处理。用以下样例检查前三行末尾的竖线是否对齐，并检查正文标点和连续图标。

```sh
printf '%s\n' '|中文测试|' '|✅❌✅❌|' '|12345678|' '你好，世界。测试：ABC！' '⚙ ⚙️ ⚠ ⚠️ 🚀 📦'
```

### 为什么不内嵌彩色 Emoji

为了统一不同平台的 Emoji 外观，我们曾尝试把 Noto Color Emoji 位图嵌入主字体。虽然 [OpenType 规范](https://learn.microsoft.com/en-us/typography/opentype/spec/sbix)允许 `sbix` 只为部分字形提供位图，但在 macOS 上测试 Ghostty 1.4.0 时遇到了两个独立问题。

- 正文变细、中文标点放大。该版本的 Ghostty 在 Core Text 渲染路径中，只要字体含有 `sbix` 表，就把没有位图的普通字形也当作彩色字形处理。这个假设的背景见 [Ghostty #1803](https://github.com/ghostty-org/ghostty/pull/1803)。
- ✅ 和 ❌ 显示为空白。实验字体中的这两个字形只有位图，缺少矢量轮廓。Core Text 能绘制位图，却返回了空的字形边界。补充占位轮廓后边界恢复为非零，但仍可能裁切位图，也无法解决正文被误判的问题。

因此保留系统字体回退。将来若要重新考虑内嵌位图，先确认目标终端能逐字形判断是否有彩色位图，再用上面的样例在常用字号下对照回退版，检查正文粗细、标点大小、连续 Emoji 的位置和裁切情况，以及表格列对齐。

## 上游更新与发布

[terminal-fonts.toml](../terminal-fonts.toml) 固定已验收的来源 tag、资产名和 GitHub 提供的 SHA-256 摘要；`observed_latest` 单独记录已检查过的上游 latest 发布 ID。当前 Lilex 构建采用已验收的 `2.700`；上游较晚发布的 `2.630` 虽然版本号更低，代码实际更新，因此不根据版本号大小判断更新。

清单中的 `[emoji]` 单独固定 Unicode 数据版本和 SHA-256。更新时同步核对 [Unicode 许可](../licenses/terminal-fonts/Unicode.txt) 及构建报告中的回退码位变化。

每个 PR 都检查三套字体的上游 latest 发布及固定版本附件摘要。新发布、资产被替换或查询失败都会让 CI 失败，不自动采用未经验收的字体。没有定时检查。

介入更新时：查看上游发布说明，修改构建 tag、资产名、摘要和成员路径，重新构建并验收四样式、编程连字、中文对齐与字符画；确认后更新 `observed_latest`。若有意继续采用旧版本，说明原因后仅更新检查基线。许可证随来源更新一起核对。

每个 PR 的上游检查仅调用少量 GitHub API；使用自动提供的 `GITHUB_TOKEN`，无需配置个人 Token、variable 或 secret。PR 未修改来源清单、转换/下载脚本、许可证或字体 workflow 时，跳过字体构建。相关输入与现有 release 指纹一致时也跳过构建及发布。更新 PR 的新提交会取消同一个 PR 的旧构建。

确需构建时，CI 下载并验证来源、构建合并版和分包 TTC，并回读校验。PR 仅提供保留三天的构建 artifact；默认分支成功构建后覆盖固定 `terminal-fonts-latest` release 的 `terminal-fonts.tar.xz` 和 `terminal-fonts.zip`，不创建版本号 release，也不累积字体附件。中文 release 正文从实际构建包读取上游版本，并链接对应发布、构建提交与安装说明。手动触发仅在默认分支发布。发布需仓库允许 `GITHUB_TOKEN` 写入 contents，并允许可更新的 release；不要为该滚动 release 启用不可变发布。

## 转换与验证

- 替换 Lilex 实际包含的 U+0020–00FF、U+0100–024F、U+1E00–1EFF、U+2000–206F、U+20A0–20CF 字符，其余基础轮廓来自更纱。
- 由来源占宽计算终端网格。优先收紧西文侧边距并居中，过宽字形缩到单格的 96%，高度保持不变；中文、框线、块字符和更纱行高保持原样。
- 编程连字符号和专用替代字形采用统一水平缩放，以保留连接几何。保留 GSUB，同步 MarkBase 锚点，移除重绘后的西文 hinting 和终端不用的竖排表。
- 输出前检查西文单格、中文双格，以及连字开关下的轮廓、字符归属和 HarfBuzz 定位。保留三套来源的版权信息，并附完整 OFL 许可证。产物使用独立名称。

转换器针对上述固定来源设计；新的 GPOS 结构或连字插入光标定位表会被拒绝。自动检查无法替代小字号、斜体边缘、粗体和框线的视觉验收。

用 ANSI 直接检查 Ghostty 的样式：

```sh
printf 'Regular: ABC abc 0123 中文测试 -> !=\n\033[1mBold:    ABC abc 0123 中文测试 -> !=\033[0m\n\033[3mItalic:  ABC abc 0123 中文测试 -> !=\033[0m\n\033[1;3mBoth:    ABC abc 0123 中文测试 -> !=\033[0m\n'
```

## 来源与许可

[Lilex](https://github.com/mishamyrt/Lilex)、[Sarasa Gothic](https://github.com/be5invis/Sarasa-Gothic) 和 [JuliaMono](https://github.com/cormullion/juliamono) 均按 SIL Open Font License 1.1 使用。完整文本分别保存在 [Lilex.txt](../licenses/terminal-fonts/Lilex.txt)、[Sarasa-Gothic.txt](../licenses/terminal-fonts/Sarasa-Gothic.txt) 和 [JuliaMono.txt](../licenses/terminal-fonts/JuliaMono.txt)，并随每份构建产物分发。
