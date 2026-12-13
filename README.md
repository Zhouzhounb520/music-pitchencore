# 天籁修音 · music-pitchencore

天籁修音把自己的演唱录音和对应的旋律谱做成一份练习材料。遇到唱不准的字，可以先听谱上要求的音，再听自己原来怎么唱、修准后怎么唱，最后跟着原伴奏重唱。首版用吉他弹唱演示。

**当前版本 0.1.4** 支持本机桌面工作台和命令行。音视频处理在本机执行，分轨模型首次使用需要下载权重。

## 项目功能

| 想做什么 | 可以怎样用 |
| --- | --- |
| 把乐谱对上自己的演唱 | 导入录音或视频，配上带歌词的 MusicXML、MXL、手录简谱表格或已校准的词谱。试听后可调整全曲调高、逐字校准时间，并为同一个字标出多个音。 |
| 听自己的声音唱准后是什么样 | 按谱修正人声音高，调节修音强度，或指定某个字保留原唱。在同一播放位置切换原弹唱和修音弹唱，比较吐字、长音和伴奏。 |
| 找出具体哪个音需要练 | 在逐字练习页上点一个字，依次听目标音、本人原唱和修音示范，查看偏高或偏低的幅度。一字多音时，可单独循环其中一个转折。 |
| 跟着伴奏检验自己有没有唱准 | 在本机练习页录下新的一遍，回听并比较两次演唱中同一个音偏高或偏低了多少。音高能稳定测出时，页面会给出偏差。也可导出修音成片和逐句跟练视频，每句按“目标音 → 原唱 → 修音”播放。 |

## 先听两段 30 秒的吉他弹唱

打开“同步对比”，按播放，在同一个字上切换“原弹唱”和“修音弹唱”。两版使用相同的试听增益，都带现场吉他。想练某个字，进入“逐字练习”，点歌词就能依次听到目标音、弹唱者的原声和修音示范。

| 歌曲与原片区间 | 修音前后试听 | 逐字练习 | 逐句跟练视频 | 修音成片 |
| --- | --- | --- | --- | --- |
| 《有何不可》 · 0:00–0:30 | [同步对比](examples/performances/you-he-bu-ke/compare.html) · [原弹唱 MP3](examples/performances/you-he-bu-ke/original.mp3) · [修音 MP3](examples/performances/you-he-bu-ke/corrected.mp3) | [点字试听](examples/performances/you-he-bu-ke/practice.html) | [11 句 · 1:42](examples/performances/you-he-bu-ke/practice.mp4) | [30 秒视频](examples/performances/you-he-bu-ke/corrected.mp4) |
| 《辞九门回忆》 · 1:03.400–1:33.400 | [同步对比](examples/performances/ci-jiu-men-hui-yi/compare.html) · [原弹唱 MP3](examples/performances/ci-jiu-men-hui-yi/original.mp3) · [修音 MP3](examples/performances/ci-jiu-men-hui-yi/corrected.mp3) | [点字试听](examples/performances/ci-jiu-men-hui-yi/practice.html) | [7 句 · 1:34](examples/performances/ci-jiu-men-hui-yi/practice.mp4) | [30 秒视频](examples/performances/ci-jiu-men-hui-yi/corrected.mp4) |

在 GitHub 阅读时，可用 **Code → Download ZIP** 下载项目。解压后，用浏览器打开歌曲目录里的 `compare.html` 或 `practice.html` 就能离线试听，无需安装。逐句视频把每句的目标音、原唱、修音各播一遍。《辞九门回忆》最后的“花”可以拆开练 **1 → 2 → 1 → 低 6**，收尾保留了现场吉他余音。

## 声音分离与修音算法

### 人声、乐器声和环境声分别去了哪里

**手机混录按“人声 + 其余现场声音”处理。** 默认使用 Demucs v4 的预训练模型 **Hybrid Transformer Demucs（`htdemucs`）**。它结合音频波形和频谱来估计声部。项目通过 `--two-stems vocals` 取得人声估计，再从原混音中减去这条人声，得到练习用的伴奏。环境声没有单独的输出轨。[模型原理](https://arxiv.org/abs/2211.08553) · [项目中的分离与回混实现](src/guitar_practice/engine.py)

| 你提供的录音 | 人声怎么获得 | “只听吉他”播放什么 |
| --- | --- | --- |
| 一段手机混录 | 程序自动用 HTDemucs 估计人声 | 原混音减去估计人声。吉他、其他乐器和房间声通常一起保留，也可能听到少量残留歌声。 |
| 原混录 + 已对齐的人声轨（`--vocal`） | 直接读取提供的人声 | 同样从原混音中减去这条人声。 |
| 独立录制的人声和吉他轨（`--vocal`、`--guitar`） | 直接读取人声轨 | 直接播放提供的吉他轨，其音量、速度和音高原样保留。 |

跟练使用的伴奏保存为 `tracks/guitar.wav`。例如，歌声和扫弦同时响起时，混进人声估计的少量弦声可能跟着修音变化；留在伴奏里的弦声按原样回混。房间混响和背景噪声也可能分布在两条轨里，本版未单独做环境声识别或降噪。

**两段公开演示都采用表中的第二种方式。** 制作《有何不可》和《辞九门回忆》时，先用 **Kim Mel-Band RoFormer**（权重 `MelBandRoformer.ckpt`）提取人声。这个模型把频谱按梅尔刻度划分为相互重叠的频带，从混合声音中估计歌声。接着把人声和原片一起交给本项目修音。两次生成报告的 `mode` 均为 `supplied_vocal_residual`，这一步会跳过 HTDemucs。[演示所用的人声模型](https://github.com/KimberleyJensen/Mel-Band-Roformer-Vocal-Model) · [Mel-Band RoFormer 论文](https://arxiv.org/abs/2310.01809)

### 怎样按谱修准，并保留原弹唱

1. **测量实唱音高。** 通过 Parselmouth 调用 Praat 的自相关算法，每 10 毫秒估计一次人声基频。在词谱标出的每个音符内，从可信的有声帧估计音高中心，与这个音符的谱面目标比较。
2. **检查有没有跟到伴奏。** 对混录，程序会把测得的音高与伴奏的基频及泛音对照，再检查两轨在该频率上的相位和强弱关系。如果音符中段至少有 6 个可测帧疑似串音，且占可测帧的三分之二以上，就保留整个音符的原混音，练习页提示“伴奏串音，已保留原声”。局部串音只保护对应位置，其余可信帧仍用于估计唱音。使用独立录制的人声和伴奏时，两者可以唱、弹同一个音，程序会跳过这项检查。[串音检测实现](src/guitar_practice/_bleed.py)
3. **从串音中找回可辨认的歌声。** 有时低音弦盖住了人声的基频，歌声的泛音仍然清楚。程序会对照两个高通频段。如果两者持续测得同一个较高的唱音，且低频干扰也出现在伴奏里，程序就从这个音符中提取与唱音相符的谐波，用它们测音和移调。这样可以单独纠正唱高的字，同时让低音弦留在原来的音高。自动分轨关闭了随机时间偏移，便于用同一录音反复比较。[人声谐波处理](src/guitar_practice/_harmonics.py)
4. **调整有声片段。** 用时域基音同步叠加（TD-PSOLA）对原声短片段加窗、移动并叠加，改变声带振动脉冲在输出中的间距。修正以音符中心和缓慢漂移为主，尽量保留颤音和吐字。已经稳定唱准、基频证据不足或手动标记保留的音符跳过。[移调实现](src/guitar_practice/_psola.py)
5. **把修正量加回原录音。** 对混录，`修音混音 = 原混音 +（修后人声 − 修前人声）`。未编辑区的人声差值为零，所以无损混音在这些位置与原录音解码后的采样一致。导出 MP4 时音轨还会经过 AAC 编码。

## 在本机打开

需要 Python 3.10–3.12（建议 3.12）、包含 `ffmpeg` 和 `ffprobe` 的 FFmpeg，以及支持中文的字体。FFmpeg 需包含 H.264、AAC、MP3 编码器。Windows 通常已有微软雅黑，Linux 可安装 Noto Sans CJK。桌面工作台需要带 Tk 的 Python，也可直接使用命令行。

在项目目录运行以下命令（Windows PowerShell）。已有脚本可继续用旧命令 `guitar-practice`。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\music-pitchencore.exe studio
```

装好后也可以双击 **启动本地工作台.cmd**。macOS / Linux 用 `python3 -m venv .venv` 建环境，激活后用 `python -m pip install -e .` 和 `music-pitchencore studio`。如果 FFmpeg 未加入 PATH，可设置环境变量 `FFMPEG`、`FFPROBE` 指向各自的可执行文件。

工作台可以生成原创示例，也可以选择自己的视频。点“导入乐谱…”读取 MusicXML、MXL 或手录简谱表格，已有校准过的 JSON 词谱可直接选用。选好词谱和输出目录后点击生成。只有手机混录、没有单独人声轨时，需要下面的分轨依赖：

```sh
python -m pip install -e ".[separation]"
```

在已激活的虚拟环境中运行。首次自动下载 Demucs 的 htdemucs 模型。Windows 建议使用匹配版本的 PyTorch 与 torchaudio，CPU 即可运行；本版的可选分离流程实测组合为 Python 3.12、PyTorch / torchaudio 2.8.0、Demucs 4.0.1。已有对齐的分轨可以完全跳过模型安装和下载。

## 五分钟跑通一个示例

下载并解压仓库后，可先双击打开[原创示例逐字练习](examples/demo/practice.html)和[原版与修音同步试听](examples/demo/compare.html)。这两个页面内嵌了声音，直接试听无需安装。

以下命令在已激活、已安装本项目的环境中运行。示例约 27 秒，包含稳定音、故意唱偏的音、一字多音和扫弦。

```sh
music-pitchencore demo --out demo-out/input
music-pitchencore render --score demo-out/input/score.json --media demo-out/input/performance.wav --vocal demo-out/input/vocal.wav --guitar demo-out/input/guitar.wav --out demo-out/result
music-pitchencore serve demo-out/result --open
```

点字即听三段，选字内的起止音可单练转折。“只听吉他”用于回唱；在 localhost 页上允许麦克风后，可以录下、回听及下载新唱的一遍。用耳机避免吉他从扬声器串入麦克风。重唱按录音时间轴与目标比较，明显晚进或自由改变速度会影响测量。

| 生成物 | 用法 |
| --- | --- |
| `corrected.mp4` | 输入含画面时生成，优先直接复用原视频流。纯音频输入的修音成品为 `tracks/mix.wav`。 |
| `compare.html` | 等试听增益比较完整原弹唱和修音弹唱。在同一播放位置切换，适合听扫弦、气声、字头和长音。音频已内嵌。 |
| `practice.html` | 离线逐字练习。目标音、原唱、修音和伴奏均嵌入文件，可整句循环或选择一个字里的部分音。浏览器录音建议用上述 `serve` 命令。 |
| `practice.mp4` | 每句依次播放目标、本人原唱和修音，歌词和当前目标音同步高亮。 |
| `score.json`、`reference.wav`、`tracks/` | 可复用的数据和音轨。词谱带实际发音时间、各目标频率、可用的原唱/修后偏差及曲线。 |
| `report.json` | 记录可测音符数量、修前修后误差、混音峰值与未编辑区差值。100 音分等于一个半音。 |

## 换成自己的录音和谱

**手机混录。** 有已对齐词谱时直接传视频。若已有从原片分离且对齐的人声，附上 `--vocal vocals.wav` 即可，程序会把原混音减去该声部作为伴奏。若是独立录制的吉他和人声，两条轨的零点和总长度需相同，分别传 `--vocal` 与 `--guitar`。可额外给 `--media` 提供画面。

```sh
music-pitchencore render --media performance.mp4 --score aligned.json --strength 0.93 --out output/song
```

**带歌词的 MusicXML。** 导入实际演唱顺序的单声部旋律（支持未压缩 XML 和 MXL）。谱中的速度、休止、时值、同字多音和连结线会转成秒。多声部文件用 `--part P1` 选主旋律；请先在制谱软件展开反复、跳转，给要单独练的倚音写明时值。伴奏和弦谱无法唯一确定人声旋律。速度可用 `--bpm` 覆盖，整体起点可用 `--offset` 平移。

```sh
music-pitchencore import-score examples/first-phrase.musicxml --out phrase.json
```

**图片简谱。** 按示例表格手工录入即可。字段用 Tab 分隔，时间单位为从录像开头起的秒数。每行一个目标音，歌词填 `~` 表示延续前一个字。音级支持 `1`、`低6`、`高1`、`♭3` 等写法。输入 `--tonic-hz` 的是现场简谱“1”的实际频率。此版本采用人工确认的谱音和对齐，不含整页图片自动识谱。

```sh
music-pitchencore import-numbered examples/first-phrase.tsv --tonic-hz 293.6648 --title 我的练习 --out phrase.json
music-pitchencore edit --media demo-out/input/performance.wav --score phrase.json --out aligned.json
```

本地校准页可叠听目标音与原片，逐字拖动实际发音边界，修改目标音的时间和频率，或标记“这个字保留原唱”。`start/end` 管谱音与修音时段，`audioStart/audioEnd` 管原唱试听的字头字尾。编辑后的 JSON 可再次生成。音符级 `keepOriginal: true` 也可直接写入 JSON。要重复生成同一输出目录，加 `--replace`；程序先完成新结果，再将上一版另存为相邻的 `.previous-…` 目录。

**调高。** 优先试听谱音与现场吉他。比如谱面降 A 而现场是 G，生成时传 `--transpose -1`，若还低 20 音分则传 `--transpose -1.20`。已在编辑器移调并保存的谱，无须再传同一移调量。单有吉他 WAV 时可用 `music-pitchencore key-hint --guitar guitar.wav --score phrase.json` 查看保守估计。该提示基于大调音级分布和分段一致性，证据不足会请用户试听，不自动改谱。

## 怎样判断吉他和音色有没有保住

在 `compare.html` 选一句既有扫弦又有人声的片段，在同一位置切换原版和修音版，听拨弦起音、气声和拖长的元音。若某个字修后不自然，可以降低修音强度，或在校准页指定这个字保留原唱。`report.json` 的 `outsideEditPeakDelta` 给出无损混音在未编辑区的最大采样差。

在逐字页把目标音高、实唱和修后曲线放在一起看。极短的装饰音和没有稳定基频的片段仍可试听，偏差数值可能留空。想衡量练习是否有效，可以用同一句的新录音与第一次实唱比较。

## 开发与许可

```sh
python -m unittest discover -s tests
```

项目代码按 [GPL-3.0-or-later](LICENSE) 发布，第三方依赖及外部模型遵循各自许可。两段真人翻唱供项目演示，录音、画面及所涉词曲的权利归各自权利人。另附的原创合成示例由仓库内代码生成。请用自制或获授权的素材发布演示与练习包。本地生成操作不上传素材，启动的编辑器和练习服务器仅监听本机回环地址。
