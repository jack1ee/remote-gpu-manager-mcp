# 配置参考

[首页](../README.md) · [工具参数](tools.md) · [安全说明](../SECURITY.md)

## 文件和目录

所有相对位置均以 `server.py` 所在目录为基准。保持安装目录可写，且仅允许可信用户修改。配置文件使用 UTF-8 JSON，同级键不允许重复。`init_config.py` 可以重复执行，保留已有设置。

| 位置 | 含义 | 发布包收录 |
| --- | --- | --- |
| `servers.example.json`、`local_projects.example.json` | 公开示例 | 是 |
| `servers.json`、`local_projects.json` | 实际 SSH 别名、目录和本机项目 | 否 |
| `exchange/` | 上传来源与下载目标，仅限单个文件名 | 否 |
| `local-workspace/` | 默认本机 Codex 项目 `scratch` | 否 |
| `codex-tasks/` | 后台任务记录、最终回答与取消标记 | 否 |
| `activity.jsonl` | 本机审批和操作事件，可能含服务器名、项目名、任务编号 | 否 |
| `review.sqlite3` | 可选钩子的审查记录 | 否 |
| 远程项目内的 `.ssh-gpu-mcp/` | 训练日志和任务元数据，可能含脚本参数 | 否 |

## SSH 与项目白名单

`servers.json` 缺省内容是 `{}`。键必须以英文字母或数字开头，后续只允许字母、数字、点、下划线和短横线，总长最多 96。`local` 和 `all` 保留。别名大小写不能冲突。IP、端口、账号、密钥和跳板配置由 Windows OpenSSH 管理。

```json
{
  "gpu-lab": {
    "root": "/srv/research",
    "projects": ["vision-demo", "evaluation"],
    "conda": ["/opt/miniconda3"]
  },
  "gpu-east": {
    "root": "/mnt/workspace",
    "projects": ["benchmark"]
  }
}
```

- `root` 和可选的 `conda` 使用绝对路径，只含英文字母、数字、下划线、点、短横线和斜杠。不要用 `~`、末尾斜杠、`..` 或软链接。`/`、`/home`、`/root` 不能作根目录。
- `projects` 是一级目录名数组。空数组只允许主机级别的工具。可用的项目必须真实存在。项目名以字母、数字或下划线开头，最多 100 个字符，后续允许空格、点、加号和短横线。
- `conda` 指向含 `bin/conda` 的安装根。`base` 和 `envs/环境名/bin/python` 可被识别。多个安装出现同名环境时取先找到的路径。脚本直接使用解释器，依赖 `conda activate` 钩子的项目需自行处理初始化。
- 建议 Linux 使用受支持的 Python 3 版本。远端通过 `/usr/bin/python3 -IBS` 运行标准库辅助程序。进程检查需要 Linux `/proc`，Git 检查需要项目根下完整的 `.git` 目录和 `/usr/bin/git`。只读 GPU 状态来自 `/usr/bin/nvidia-smi`。
- SSH 使用 `BatchMode=yes`、`StrictHostKeyChecking=yes`，普通会话关闭代理转发、X11 和端口转发。为此项目使用可信、专用的 SSH 配置，确保非交互登录不会向标准输出打印额外内容。

## 本机项目

`local_projects.json` 只用于本机 Codex。示例中的额外目录必须先创建。可以删除 `scratch`，或用 `{}` 不登记任何本机项目。

```json
{
  "scratch": "local-workspace",
  "vision": "D:\\Work\\vision-demo"
}
```

仅 `local-workspace` 可以使用相对路径。其他项目使用实际存在的独立绝对路径，避免用户主目录、磁盘根目录、目录联接，以及服务所在目录、其父目录和子目录。**查询本机现有会话时省略 project 会申请跨项目访问**，即便本机项目列表为空也需注意这项独立权限。

## 其他 MCP 客户端

支持拉起本地 stdio 进程的客户端可按各自格式添加以下条目。替换两个绝对路径。Windows 确认框需要可交互的桌面。

```json
{
  "mcpServers": {
    "ssh-gpu": {
      "command": "C:\\Tools\\remote-gpu-manager-mcp\\.venv\\Scripts\\python.exe",
      "args": ["-I", "-B", "-X", "utf8", "C:\\Tools\\remote-gpu-manager-mcp\\server.py"]
    }
  }
}
```

## 审批与自动审查

未安装钩子时，普通只读请求由客户端控制，写入、传输、执行、控制以及敏感会话访问需在 Windows 确认。长提示词的审查框使用 Tkinter。超时和拒绝不会代为批准。

安装 [Antigravity PreToolUse](https://antigravity.google/docs/hooks/) 后，服务会尝试识别桌面应用的启动链及用户配置，匹配本次工具名和参数。每条预审记录仅可使用一次，有效期 180 秒。钩子在审查时拒绝异常请求，服务未能验证预审记录时仍保留 Windows 确认。

| 请求 | 识别到钩子时的处理 |
| --- | --- |
| GPU、项目、进程、日志、文件等只读请求，已登记项目内的线程元数据 | 可自动审查通过 |
| 下载至 `exchange/` 未占用的文件名 | 可自动通过，服务端再次以独占方式新建 |
| 新建普通 `.txt`、`.md`、`.rst`、`.log` | 仅限普通路径和安全文件名，排除脚本头、隐藏路径、代理指令和部分配置文件 |
| 覆盖、上传、新建代码、运行脚本、启动训练、暂停或恢复、启动或取消 Codex | 交给客户端常规权限规则，是否询问取决于客户端设置 |
| 终止进程、向已有线程发消息、读取回复或目标正文、本机跨项目查会话、创建或修改目标、在配置临时代理的机器上启动 Codex | 强制要求确认 |

`approval_mode=antigravity` 表示识别到桌面启动来源和已安装的钩子。独立运行 `check.py` 时预期为 `windows`。桌面安装路径或进程树与 `antigravity_host.py` 不符时也会回到 Windows 确认。请勿自动点击审批框。

## Codex

GPU、文件和训练管理均可独立使用。需要 Codex 时，在选定的主机完成 CLI 安装、登录和项目检查。用 `codex_status` 预检 CLI，登录状态无法证明模型网络可用。

| 功能 | 需要的环境 |
| --- | --- |
| Windows 交互 | 受支持的 Codex 桌面或 npm 安装，可用的 `codex app-server proxy`。桌面自动打开依赖 [codex:// 链接](https://learn.chatgpt.com/docs/app/commands) |
| Linux 交互 | 运行中的共享服务。桥接器查找 `~/.local/bin/codex` 或用户目录下的 app-server-daemon 包。自动开终端要求前一个路径能执行 `codex resume --remote unix://` |
| Windows 后台任务 | %APPDATA% 下的 npm Windows x64 Codex 二进制文件，见 `codex_agent.py`。依赖 pywin32 |
| Linux 后台任务 | `~/.local/bin/codex`，支持 `exec --ephemeral` 及所用沙箱选项 |

线程功能依赖 [App Server 接口](https://developers.openai.com/codex/app-server/)，包括随版本变化的实验性能力。不同客户端可能连接不同服务，未加载的对话无法保证实时同步。若返回不明，先按完整 UUID 查询。界面启动请求不保证窗口连接成功。找不到 Windows Terminal 时会尝试新建系统控制台。

## 可选代理

默认不探测或转发专用代理端口。交互线程始终使用目标机器上现有服务的网络环境。**以下选项只影响限时后台任务**，放在某台主机的配置内。无需求时不填。

```json
{
  "gpu-lab": {
    "root": "/srv/research",
    "projects": ["vision-demo"],
    "remote_proxy_port": 8080,
    "temporary_proxy": {
      "expected_host": "compute.example.org",
      "local_port": 8081
    }
  }
}
```

1. 配置 `remote_proxy_port` 后，先测试目标机的回环端口是否有监听。仅选用自己信任的 HTTP 代理，TCP 探测不验证服务身份。
2. 若未命中，配置 `temporary_proxy` 会要求在启动前明确确认。`expected_host` 必须匹配 `ssh -G` 解析得到的 HostName，`local_port` 为 Windows 回环代理端口。若 SSH 配置已有其他转发，任务拒绝启动。
3. 临时转发请求将目标机的随机回环端口连到 Windows 代理，随本次 SSH 连接退出而关闭。共享机器上其他用户可能访问该端口。需确认服务端 SSH 设置允许并限制回环监听。没有可信网络隔离时请保持关闭。
4. 未指定可用代理时，后台 CLI 沿用环境网络。`transport=direct` 表示 MCP 没有为该任务设置代理。

## 升级与卸载

- 更新前先核对后台 Codex 任务，备份本地配置和所需记录。将新版公开文件放回同一目录，更新虚拟环境依赖，重跑初始化与检查，再重载服务。迁移目录时要同步更新客户端配置里的路径。
- 从旧版迁移时，以前传入 `minutes` 或使用 `codex_result` 的单次作业请改用 `start_codex_task`。
- 暂停自动审查可将 `$HOME\.gemini\config\hooks.json` 的 `ssh-gpu-review.enabled` 设为 `false` 并新开会话。
- 卸载时只移除 `hooks.json` 中的 `ssh-gpu-review` 和 `mcp_config.json` 中的 `mcpServers.ssh-gpu`，重载客户端。检查所需文件和结果后再处理本地目录。勿用旧备份覆盖其他配置。已脱离 SSH 的远程训练需要单独管理。
