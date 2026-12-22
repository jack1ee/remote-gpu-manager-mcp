# Remote GPU Manager MCP

**从 Windows 管理多台 Linux GPU 服务器，在同一条 Codex 对话里跟进实验。**

[English](README.en.md) · [配置详解](docs/configuration.md) · [28 个工具](docs/tools.md) · [安全边界](SECURITY.md) · [贡献指南](CONTRIBUTING.md) · [MIT](LICENSE)

在 Antigravity 里发一句话，就能让助手先查资源、再给出可核对的实验计划。

> 检查所有已登记的服务器，找出同一台机器上两张空闲显存各不少于 24 GiB、利用率不超过 10% 的卡。列出机器、GPU 编号和剩余显存。只查询，等我选定后再启动。

Remote GPU Manager MCP 在 Windows 上通过 stdio 接收工具调用，通过 OpenSSH 把一次性 Python 辅助程序送到 Linux。只查 GPU 和文件时，远端无需安装 MCP SDK、Codex 或常驻服务。

```mermaid
flowchart LR
    A["Antigravity / MCP 客户端"] -->|stdio| B["Windows · Remote GPU Manager MCP"]
    B -->|OpenSSH| C["Linux · 项目 A"]
    B -->|OpenSSH| D["Linux · 项目 B"]
    B -.->|可选| E["本机 Codex 桌面"]
    C -.->|可选| F["远程 Codex 线程"]
```

| 场景 | 你可以做什么 | 运行前的检查 |
| --- | --- | --- |
| 挑选显卡 | 按空闲显存和利用率筛选，多机并行查询 | 启动前再检查一次，显卡不会被预留 |
| 更新代码 | 读写文本、传输文件、看 Git 状态 | 默认只新建，覆盖时核对旧文件 SHA-256 |
| 跟进训练 | 指定 Conda 环境和 GPU，后台运行，按任务编号看日志 | 进程控制前核对项目、PID、启动时间和进程树 |
| 协作写代码 | 新建或接入 Codex 线程，查看回复、追加或替换目标 | 修改目标需获取最新快照并单独确认 |

> [!WARNING]
> 适合自己管理的工作站和可信项目。批准执行的 Python 程序拥有远程 SSH 账号的权限，可能访问项目目录之外的资源。共享机器请使用独立的低权限账号。先读 [安全说明](SECURITY.md)。

仓库名为 `remote-gpu-manager-mcp`。MCP 服务名仍为 `ssh-gpu`，已接入的客户端无需修改配置。

## 1. 在 Windows 上离线试跑

使用 Windows 10/11、PowerShell 和 **64 位 Python 3.12**。解压源码后，在包含 `server.py` 的目录执行。安装依赖需要网络，后两步无需 SSH 或模型账号。

```powershell
python -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install -r requirements.lock
& $py -I -B -X utf8 init_config.py
& $py -I -B -X utf8 check.py
```

看到 `ssh-gpu 28 tools` 和 `0 SSH aliases` 就说明本机服务能通过 MCP 通信。`check.py` 会启动并结束一个临时客户端和服务端。日常使用由 MCP 客户端启动服务，无需保持 PowerShell 打开。

初始化会新建空的 `servers.json`、含 `scratch` 的 `local_projects.json` 和三个运行目录。重复执行会保留已有配置并重新检查。若只使用本机 Codex，直接跳到第 3 步。

## 2. 接入第一台 GPU 服务器

准备 Windows OpenSSH 客户端和一台可用密钥或 SSH Agent 登录的 Linux 主机。远端需有 `/usr/bin/python3`，查卡需要 `/usr/bin/nvidia-smi`。先在 `$HOME\.ssh\config` 中定义别名。以下主机名是示例，请替换成自己的地址和账号。

```sshconfig
Host gpu-lab
    HostName compute.example.org
    User researcher
    IdentityFile ~/.ssh/id_ed25519
    IdentitiesOnly yes
```

先手动连接，向管理员核对主机指纹后再接受。MCP 要求主机密钥已受信任，并使用非交互登录。

```powershell
ssh gpu-lab
# 在远程执行 exit，回到 PowerShell 后检查非交互登录
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes gpu-lab "whoami"
```

假设项目目录是 `/srv/research/vision-demo`，将下面的内容写入 `servers.json`。每个键对应 SSH 别名，`projects` 只填 `root` 下一级的真实目录名。无需 Conda 时可省略 `conda`。

```json
{
  "gpu-lab": {
    "root": "/srv/research",
    "projects": ["vision-demo"],
    "conda": ["/opt/miniconda3"]
  }
}
```

```powershell
& $py -I -B -X utf8 init_config.py
& $py -I -B -X utf8 check.py --live
```

`--live` 只读检查所有登记主机的项目目录、Conda 环境和 GPU，连接失败时返回非零退出码。配置示例见 [servers.example.json](servers.example.json)。

## 3. 注册到 Antigravity

先打开一次 Windows 桌面版，确认 `$HOME\.gemini\config` 已存在。以下脚本修改当前用户的 [MCP 配置](https://antigravity.google/docs/mcp/)，保留其他服务，已有同名但不同的条目会阻止写入。

```powershell
& $py -I -B -X utf8 register.py
& $py -I -B -X utf8 check.py --registered
```

在 **Plugins → Installed → MCP Servers** 找到 `ssh-gpu`。必要时只重载此服务，开启一个新对话。先试一句离线查询。

> 只调用 ssh-gpu 的 list_servers，返回版本、审批模式、可用的服务器别名和项目名。

默认使用 Windows 确认框。可选的 [PreToolUse 钩子](https://antigravity.google/docs/hooks/) 会自动审查普通只读查询、下载到新文件、新建受限的普通文本。其他变更进入 Antigravity 的常规权限流程，终止训练、读取聊天正文和修改目标等操作要求明确确认。请先读 [审批表](docs/configuration.md#审批与自动审查)，再决定是否安装。

```powershell
& $py -I -B -X utf8 register_review.py
& $py -I -B -X utf8 check.py --hook
```

其他支持 stdio 的桌面客户端可以 [手动配置](docs/configuration.md#其他-mcp-客户端)。自动审查仅适用于能识别启动来源的 Antigravity 桌面版。

## 4. 跑一次实验

**先制定计划**

> 在 gpu-lab 上核对 vision-demo 项目、可用 Conda 环境和 train.py。用 gpu_status 筛选空闲显存至少 24576 MiB 且利用率不高于 10% 的卡。给出脚本、参数和卡号，先不要启动。

**确认后启动并核验**

> 按我确认的计划调用 start_training，显式传入刚才的阈值和卡号。保留 job_id，用 list_jobs 和 read_logs 检查启动情况。若请求超时，先查询已有任务，避免重复启动。

**只读跟踪**

> 用这个 job_id 的最后 100 行日志总结当前 epoch、最新验证指标和异常。保持进程原样。

也可以先用 `run_python` 进行最长 120 秒的前台检查。暂停通常仍占用显存。涉及控制时先用 `inspect_process` 展示目标及子进程，再用同一次检查的 `snapshot` 操作。详见 [工具与参数](docs/tools.md)。

## 5. 可选的 Codex 交互线程

需要对应主机已登录的 Codex CLI 和可用的 [Codex App Server](https://developers.openai.com/codex/app-server/)。CLI 路径、兼容性和网络要求见 [Codex 配置](docs/configuration.md#codex)。

> 在 gpu-lab 的 vision-demo 中用 start_codex 新建交互线程，标题为“验证指标复核”。首条消息要求只读检查评估逻辑和最近日志，返回 thread_id，自动打开窗口。

| 目的 | 工具 | 保留的标识 |
| --- | --- | --- |
| 创建持续对话并提交首条消息 | `start_codex`，默认只读 | `thread_id` |
| 向同一对话追问 | `codex_thread_status` → `send_codex_message` → `codex_thread_reply` | 同一 `thread_id` |
| 修改已有 /goal | 查看目标快照，再用 `set_codex_goal` 的 `append` 或 `replace`，每次确认 | `thread_id` 和 `goal.snapshot` |
| 运行独立限时任务 | `start_codex_task` → `codex_result`，默认 20 分钟 | `task_id` |

`display="auto"` 默认在本机打开 Codex 桌面，远程通过 Windows Terminal 连接同一 UUID。`display="none"` 仍会发送首条消息。窗口没出现时，先查原线程状态，再使用返回的 `ui.resume_command` 恢复。每次调用 `start_codex` 都会创建新对话。

## 常见问题

| 现象 | 先检查 |
| --- | --- |
| 本机检查成功，Antigravity 找不到工具 | 确认使用项目内 `.venv` 注册，运行 `check.py --registered` 并重载服务 |
| SSH 能手动登录，但工具连接失败 | 用上面的 BatchMode 命令核对别名、Agent 和指纹。远程非交互 shell 不应向标准输出打印欢迎语 |
| 没有可用项目或环境 | 项目不能是软链接。检查路径大小写、权限和 Conda 根目录，调用 `list_files` 时只传 server |
| 窗口没有打开或首轮状态不确定 | 用原 UUID 查询，核对 Codex 登录、服务和终端安装，避免重复创建 |

[升级与卸载](docs/configuration.md#升级与卸载) · [运行测试与构建发布包](CONTRIBUTING.md) · [报告安全问题](SECURITY.md)

本项目按 [MIT 许可证](LICENSE) 分发。项目独立维护，与 Google、OpenAI 和 NVIDIA 无隶属关系。
