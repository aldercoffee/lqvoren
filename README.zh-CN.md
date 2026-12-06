<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/wordmark/lqvoren-lockup-horizontal-dark.svg">
    <img src="assets/brand/wordmark/lqvoren-lockup-horizontal-light.svg" width="420" alt="lqvoren">
  </picture>
</h1>

<p align="center"><strong>AI 不应该只属于少数人。每个人都应该能部署自己的 AI 服务器。</strong></p>

<p align="center"><a href="README.md">English</a> | <a href="README.zh-CN.md">简体中文</a></p>

> **项目还处于早期开发中。** 

<p align="center"><img src="assets/readme/lqvoren-demo.gif" width="800" alt="lqvoren 启动模型：加载时状态卡发光，然后运行并回答请求；监控页显示实时速度和专家分布；模型页显示 Hugging Face 上的热门模型"></p>

lqvoren 把你的 Windows 电脑变成一台私人 AI 服务器：选一个模型，点启动，电脑或局域网里的应用就能通过标准 AI 接口跟它对话。数据留在本机，不用订阅。运行靠引擎，你可以自己选：llama.cpp 能用大多数显卡或只用 CPU，也可以接你已经在跑的服务器；如果是 NVIDIA RTX 50 系列显卡，还可以用 [Basalt](https://github.com/jesdga95/basalt)，它会把装不进显存的模型部分放在系统内存里，所以 16 GB 显存的卡也能跑大型混合专家模型。


## 你需要什么

你需要 64 位 Windows 10（1903 或更新）或 Windows 11、Python 3.10 或更新版本，以及 Git。

| 引擎 | 显卡 | 模型 | 状态 |
| --- | --- | --- | --- |
| **Basalt** | 只支持 NVIDIA GeForce RTX 50 系列（Blackwell），驱动 R580 或更新，CUDA 13 运行时 | `.basalt` 包 | 完整支持 |
| **llama.cpp** | NVIDIA（CUDA）、AMD 或 Intel（Vulkan），或者不用显卡 | `.gguf` 文件 | **实验性：还没用真实模型测试过** |
| **外部服务** | 本机不需要 | 对方服务提供什么就支持什么 | 转发到 OpenAI 兼容服务器，比如 LM Studio 或 Ollama，本机或别的机器都行 |

内存和硬盘占用看模型而定：在 Basalt 上跑大模型，建议准备 32 GB 以上系统内存，每个模型 20 GB 以上硬盘。


## 开始使用

1. 从[最新版本](https://github.com/aldercoffee/lqvoren/releases/latest)下载 `lqvoren_beta_win.zip` 并解压，或者克隆仓库：

   ```powershell
   git clone https://github.com/aldercoffee/lqvoren.git
   ```

   然后双击那个文件夹里的 `start-lqvoren.bat`。下载的引擎和（默认情况下的）模型也放在这个文件夹里。
2. 在**设置** → **推理引擎**里配好一个引擎：下载 Basalt 或 llama.cpp，或者在参数方案里填你已经在跑的服务器地址。
3. 第一次用的时候，lqvoren 会问你把模型放在哪。在**运行**页面选引擎和模型，然后点**启动**。

要更新的话，把最新版本解压覆盖到原来的文件夹（你的设置、引擎和模型都会保留）；如果是克隆的，运行 `git pull`。

哪些模型能跑，取决于你的引擎版本。见 [Basalt 模型指南](https://github.com/jesdga95/basalt)。


## 你的数据

属于你的东西（设置、参数方案、统计、密钥、配对过的设备、备份、自己添加的插件）都在 lqvoren 里的 `data` 文件夹，别处没有。
删掉它，lqvoren 就回到全新状态；删了不能恢复。引擎在 `engines` 里，模型仍在**设置**里列出的文件夹中（可以添加多个）。


## 里面有什么

| 页面 | 作用 |
| --- | --- |
| 运行 | 状态、启动/停止/重启、引擎切换、常用设置、显存估算（llama.cpp 下只是大致数值）。 |
| 监控 | 仅 Basalt：实时生成速度、专家分布、显卡状态。 |
| 请求 | 仅 Basalt：最近的输入、思考、输出和工具调用，还有一个“立刻回答”按钮。 |
| 统计 | 仅 Basalt：token 用量、活跃热力图、速度趋势、API 价格对比、电费。 |
| 模型 | 在 Hugging Face 上搜索你的引擎能读的模型，下面推荐近期热门和新模型；下载支持断点续传和校验；也列出你本地已有的模型文件。 |
| 参数方案 | 保存好的设置组合。 |
| API | 地址、模型名、密钥、示例、局域网开放。 |
| 远程连接 | 设备、密钥和配对；装了 Tailscale 插件后可以在外面连这台电脑。 |
| 插件 | 开关插件，删除插件。 |
| 日志 | 程序和引擎日志。 |
| 设置 | 外观、语言（中文或英文）、文件夹、引擎和版本、环境检查。 |

- 可以离线使用，不发送任何遥测数据。
- 多张显卡：可以选择用哪几张、怎么配合（peer、split 或每卡一份的 pool），以引擎版本和模型支持的为准。还没在多于一张显卡的电脑上测试过。
- 空闲时可以卸载模型，把显存还给 ComfyUI 或游戏。

<table>
  <tr>
    <td><img src="assets/readme/run.png" alt="运行页：模型正在运行，显示生成和读提示词的速度、显存和这台电脑的内存"></td>
    <td><img src="assets/readme/monitor.png" alt="监控页：解码和预填充速度，以及模型的专家放在哪里"></td>
  </tr>
  <tr>
    <td><img src="assets/readme/models.png" alt="模型页：Hugging Face 上你的引擎能读的格式里的热门和新模型"></td>
    <td><img src="assets/readme/environment-check.png" alt="环境体检：所选引擎需要什么，在这台电脑上检查一遍"></td>
  </tr>
</table>


## 插件

推理引擎（Basalt、llama.cpp、外部服务）是 lqvoren 自带的。其他都是可选插件，需要才装：从[最新版本](https://github.com/aldercoffee/lqvoren/releases/latest)（或插件作者那里）下载它的 zip，解压到 lqvoren 的 `data\plugins` 文件夹，然后在**插件**页面点**重新扫描**并打开它。

插件在你打开之前都是关闭的，打开前 lqvoren 会先告诉你这个插件被允许做什么；更新后要得更多的插件会先停用，等你同意。只装你信任的插件；应用类插件会先显示它们想做的改动，写入前还会留一份备份。

| 插件 | 作用 |
| --- | --- |
| 通用 | 显示地址、模型名和密钥并带复制按钮，还有配置说明。不改任何文件。 |
| LM Studio Bionic | 把这个服务器加进 Bionic 的外部 API 模型里。 |
| Tailscale | 通过你的私有网络远程连接。 |


## 常见问题

**lqvoren 说 Basalt 在我的显卡上跑不了。**
Basalt 需要 NVIDIA Blackwell架构显卡（RTX 50系/RTX Pro以及Blackwell计算卡）。可以在运行页给方案换一个引擎（llama.cpp 能在大多数显卡和 CPU 上跑），或者让 lqvoren 指向你已经在跑的服务器。

**模型装不进我的显存。**
大模型本来就是这样：Basalt 会把剩下的部分放在系统内存里用 CPU 跑，速度会慢一些。可以调低上下文长度，或者换个更小的模型。

**端口已被占用。**
在参数方案里改端口，或者在设置里打开自动选择端口。



## 项目

lqvoren 是一个独立项目，与 Basalt 或 llama.cpp 项目没有隶属关系。每个模型都有各自的许可，下载时即表示你接受它。

