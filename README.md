# AudiobookSync · 听读制书

将中文 EPUB 和分集真人录音对齐，生成能同步高亮原文的听读书。保留原书阅读顺序和正文，支持一集跨章、多集合并、局部配音以及断点续做。

## 快速开始

1. 准备 Windows 10/11 x64 和 [Python 3.13 x64](https://www.python.org/downloads/windows/)，安装时保留 pip、Tcl/Tk 和启动器，或将 Python 加入 PATH。
2. 将源码 ZIP 解压到可写目录。双击 **start.cmd**，首次运行会询问安装版本。选择 1 安装 CPU 版，选择 2 安装 NVIDIA GPU 版。输入其他内容可取消。额外的 EPUBCheck 可按需选择。
3. 选择未配音的原版 EPUB 和单本书的音频文件夹。点击「扫描文件」，核对集号和缺号。
4. 点击「试做前 2 集」，在匹配报告中查看对应章节和匹配率。用兼容的阅读器试听后，再点击「生成听读书」。默认输出到 output 文件夹。

首次安装从 PyPI 下载所选依赖，从 [ModelScope 的 Paraformer 仓库](https://www.modelscope.cn/models/iic/speech_paraformer-large-vad-punc_asr_nat-zh-cn-16k-common-vocab8404-onnx) 下载约 258 MB 的中文模型及配套文件。程序会核验三个文件的 SHA-256。后续制书使用本地计算，无须提供账号或上传书籍及录音。请遵守各组件及模型的使用条款，并仅处理有权使用的内容。

## 选择安装版本

| 选项 | 适用情况 | 安装内容 |
| --- | --- | --- |
| CPU | 节省空间、无独显、首次试用 | CPU 推理库和基础模型，无 NVIDIA 依赖 |
| NVIDIA GPU | 批量识别，有支持 CUDA 12 的显卡及驱动 | GPU 推理库、CUDA 运行库、本地生成的分段模型，建议预留数 GB |
| 附加 EPUBCheck | 检查标准内嵌成品 | 另装校验组件，需要自行安装 Java 17 并加入 PATH |

重新运行 **install.cmd** 可修复或切换版本。两种环境相互隔离，共用基础模型。自动模式优先使用 GPU 编码，解码使用 CPU。GPU 不可用时自动回退。若遇到显存不足，请先将并发调至 1。下载中断可以重新安装，已通过校验的模型文件会被复用。

## 输入与输出

- 原书应为未加密的中文 EPUB 2 或 EPUB 3，具有 NCX 或导航目录及可提取的正文段落。扫描图像、重度改编、非普通话和特殊排版可能需要人工处理。
- 支持 MP3 和 AAC 编码的 M4A。按 0001 序章.mp3、书名 第2集.m4a 等格式命名。递归扫描子文件夹，集号必须唯一。无编号文件跳过，缺集部分保留原文。请把预告或花絮移出选定范围。
- **标准内嵌音频** 为默认模式，生成 EPUB 3 Media Overlays，音频随书保存。制作时建议额外预留所选音频两倍大小的空间。超大文件需要阅读器支持 ZIP64。
- **轻量外置音频** 是实验性扩展。保留原录音时间轴，在 META-INF/audiobooksync.json 写入文件名映射，SMIL 引用按大小和哈希标识的外部资源。需要支持此扩展的阅读器（如 Readest Sync Lab）另行绑定音频目录。普通阅读器不保证播放，使用内置校验，不能按标准内嵌版验证。
- 书中不包含任何预置录音。公开版未附特定专辑的片头片尾样本，留空默认不剪。可按秒填写开头与末尾各跳过多久。默认另尝试去掉集数报读，要保留完整音频请两端填 0 并勾选保留报数。
- 可导入 UTF-8 CSV 为单集指定绝对起止时间（秒），优先于统一裁剪和报数选项。

~~~csv
episode,begin,end
1,12.5,540.2
2,13,601
~~~

## 续做与异常

同一本原书和同一音频目录共用进度。新增录音时保留旧音频，在范围中包含以前的集数，或留空处理全部。程序按内容校验并复用识别记录，最近一次成品未移动时还可复用未变化的章节。更新内嵌版仍需写出新的 EPUB，不会覆盖已有书。

默认要求原文与录音两项读音匹配率均达到 78%。比例用于筛查，无法保证逐字正确。程序遇到低匹配、异常跳段或重叠时保存进度并暂停出书。点击「匹配报告」核对集号、文本版本及切点，关闭报告后重新运行。

## 命令行

在解压目录打开 PowerShell，替换下面的示例路径。

~~~powershell
.\install.cmd cpu
.\cli.cmd .\books\example.epub .\audio\example --scan
.\cli.cmd .\books\example.epub .\audio\example --limit 2
.\cli.cmd .\books\example.epub .\audio\example --start 1 --end 50 --workers 2 --output-mode embedded
.\cli.cmd --help
~~~

安装 GPU 版可用 .\install.cmd gpu，附加校验工具可在安装命令末尾加 --check。制书时单独传 --check 启用 EPUBCheck。

## 本地数据与开发

运行环境、模型、设置和项目缓存位于 .local。关闭程序后可删除不使用的 .local/cpu 或 .local/gpu 环境，再运行安装程序选择保留的版本。删除 .local/projects 会丢失转写进度。请勿公开设置、报告、书籍、录音或成品，外置成品的索引也包含音频文件名。

在 CPU 版安装完成后运行单元测试，无需提供个人书籍或音频。

~~~powershell
.\.local\cpu\Scripts\python.exe -m unittest discover -s tests
~~~
