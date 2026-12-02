# Personalbot V3 Windows 验收记录

## 应用目录版

Windows x64、Chrome 临时用户、独立样本工作区。应用页使用移植的 nanobot React 组件。桌面与 390 × 844 视口实测覆盖搜索、类型与就绪筛选、自定义 MCP、JSON 导入、编辑连接、凭据保留和共享代理。Microsoft Learn 真实返回 3 个工具。页面启用工作区、勾选搜索、保存「每次确认」后，聊天输入框可选择此服务，单次审批后收到真实查询结果。该定向浏览器回归的模型决策使用测试替身。

Chrome 与 Docker 实测覆盖镜像中的 Python 程序从安装、启用、将示例带回聊天到测试、更新、卸载的操作。公共目录中的 Obsidian Agent CLI 经隔离安装、运行帮助、更新与卸载。Playwright 预设经用户确认准备依赖，随后在断网容器内启动并发现 25 个工具。22 个本地预设支持页面准备依赖，具体运行条件以对应服务为准。

OAuth 使用受控回环服务验证浏览器回调、PKCE、拒绝无效状态、刷新、取消及 Windows 凭据管理器。Notion 的公开授权元数据、Microsoft Learn 经 HTTP CONNECT 代理的 TLS 连接已实测。未以真实 Notion 用户账号授权。对应测试见 `tests/apps_forms_browser.py`、`tests/apps_browser.py`、`tests/cli_apps_browser.py`、`tests/extensions_oauth.py` 和 `tests/mcp_shared_proxy.py`。

## 原 V3 发行基线

2026-12-02，Windows x64、Chrome、官方 CPython 3.12.10。两条正式 WebUI 场景均取得真实成功记录。模型使用本机已有的公开 Qwen2.5 3B，Ollama 兼容端点仅监听本机，模型通过 WebUI 的随机工具调用往返测试。全程未使用云端服务密钥。样本项目、私有标记和组合插件由验收程序创建。

## 终端与运行验证

| 入口 | 实际操作与结果 |
| --- | --- |
| Windows 隔离后端 | Docker Desktop Linux Engine 29.6.1，Python 3.11.18 镜像 ID 前缀 ef56ae98435c。三个独立容器的父子进程均能读到项目副本，均无法读取真实项目和私有标记。对 example.com:443 连接依次失败、成功、失败。三次退出码均为 0。 |
| 正式 WebUI + 脚本模型 | 在 Chrome 页面检测镜像。模型测试替身请求局部修改 VALUE，再调用真正的容器运行 unittest，1 个测试通过，退出码 0。断网重跑无审批。联网命令获一次批准，下一次恢复断网。 |
| 磁盘和运行卡 | 对两个新增文件仅批准 keep.txt，实查 omit.txt 未写入。直接命令的标记未进入模型请求或后续历史。进程等待输入后收到 browser-answer，返回退出码 7。断网容器内的 HTTP 服务经本机预览返回页面，停止后入口关闭。 |
| 正式 WebUI + 真实模型 | Qwen 调用 edit_files 修改项目，预览核对 VALUE 从 1 改到 2 后批准。模型两次调用 run_terminal 真实运行 unittest，均为 1/1 通过、退出码 0；断网重跑没有审批弹窗。在同一工作区从输入框用 ! 发起父子进程检查，公网连通性为失败、单次批准后成功、再执行失败。只勾选 keep.txt 后核对项目磁盘。输入、停止、静态预览及只读二进制产物 ZIP 的内容核对也通过。 |
| 联网边界 | 单次批准后的父子进程通过 DNS 和系统 CA 验证访问 PyPI 的 packaging 元数据，两次均为 HTTP 200。访问合成 Windows 宿主监听端口被拒。强制结束测试主程序时，联网任务容器随之退出。 |

## 联网与工具扩展

| 入口 | 实际操作与结果 |
| --- | --- |
| 正式 WebUI + 公共市场 | Chrome 在 skills.sh 查找并预览 vercel-labs/skills 的 find-skills，从真实来源安装并在样本工作区启用。随后导入本机验收用组合插件 ZIP，内容包括 project-docs 技能、模板和 Microsoft Learn 的真实远程服务连接。 |
| 授权与聊天 | 控制台连接 https://learn.microsoft.com/api/mcp ，发现三个工具，初始均关闭。只为 microsoft_docs_search 选择「每次确认」。聊天输入 $project-docs 后，脚本模型请求 read_file、MCP 搜索、网页搜索及读取。实际批准 MCP 调用，服务返回搜索结果。 |
| 网页和正文 | Bing RSS 返回公开搜索摘要。从结果打开 https://docs.python.org/zh-cn/3/library/unittest.html 后在本机提取正文。聊天界面显示「仅取得搜索摘要」和「已读取正文」，可追溯来源、方法与项目 README.md 第 1 行。上述服务未使用凭据。 |
| 服务范围 | 当前版本默认使用 Bing RSS 搜索并在本机提取正文。另可选择 Brave Search，使用真实 Brave 密钥的调用仍待验证。 |
| 本地扩展和协议 | 隔离容器运行真实 CLI（退出 0）及本地 stdio MCP 测试服务，读取临时项目。使用 MCP Python SDK 1.26.0 的本机受控服务分别验证 Streamable HTTP 与旧 SSE 及撤销授权。 |
| 正式 WebUI + 真实模型 | 同一话题中分步要求 Qwen 使用已安装的 project-docs 技能、读取真实 README、调用获准的 microsoft_docs_search、搜索 Python 文档，再读取命中的官方 URL。页面实际完成 MCP 调用与 Bing 查询；明确指定 URL 后，正文工具取得 2,585 字符的正文摘录供模型回答。回答包含项目命令 python -m unittest discover 和 unittest.TestCase 用途，页面保留来源、正文和工具活动。 |

## 独立发行与旧版回归

在临时目录仅复制 Personalbot 源码、打包文件和许可证。构建使用未安装 nanobot 的官方 CPython 3.12 x64；解压 EXE 的 Python 导入路径全部位于发行目录。限制 PATH 并设置无效的外部 Python 路径后，启动器和本机 WebUI 均可运行。浏览器回归覆盖项目历史、源码定位、偏好、附件副本及再次解压启动。V2 ZIP 的 SHA-256 仍为 D2FD6DC118A79EEE664D141649FB8D800BAD8C48748876B8031412350268C744。

终端浏览器场景见 tests/terminal_browser.py，技能及扩展组合场景见 tests/skills_live.py，网页设置页场景见 tests/web_public_live.py。开发机上的功能记录不能证明其他 Windows 安装的 Docker 引擎或镜像已经通过检测。
