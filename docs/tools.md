# 28 个 MCP 工具

[首页](../README.md) · [配置](configuration.md) · [安全边界](../SECURITY.md)

调用时 `server` 传 SSH 别名。仅本机 Codex 操作用 `local`。`project` 是白名单中的项目名，`path` 从项目根开始，用正斜杠分隔。下面的 JSON 是 MCP 工具参数，示例假设已配置 `gpu-lab` 和 `vision-demo`。

## 资源和文件

| 工具 | 输入和结果 |
| --- | --- |
| `list_servers` | 无参数。本地读取配置、版本、审批模式和交换目录，不检查在线状态 |
| `gpu_status` | 默认 `server="all"`。按 `min_free_mib` 和 `max_utilization` 返回各卡的 `eligible`，单机失败在结果中单列 |
| `list_files` | 只给 server 时列出实际存在的项目和 Conda 环境。指定 project 后可传 path、offset 和 limit，每页最多 200 条 |
| `read_file` | UTF-8 文本，从第 1 行开始，默认 200 行。最多 500 行或 64 KiB。超过 2 MiB 只返回元数据，最大 64 MiB |
| `write_file` | `content` 最多 512 KiB。`expected_sha256="new"` 只新建。替换时传上次读取的 SHA-256，远端父目录需存在 |
| `upload_file` | 从 `exchange/` 的 `local_name` 上传到项目相对路径，覆盖规则同上，最大 64 MiB |
| `download_file` | 从项目下载到 `exchange/` 下全新的 `local_name`，最大 64 MiB。传输后核对长度和摘要 |
| `git_status` | 读取项目自身的分支和短状态。仅支持项目根下有独立 `.git` 目录的仓库 |

**选择显卡**　调用 `gpu_status`。先将结果按主机分组，再检查同一主机的合格卡数。启动前重新检查资源，避免多个实验同时选中同一张卡。

```json
{"server": "all", "min_free_mib": 24576, "max_utilization": 10}
```

**安全覆盖文件**　先读 `read_file`，审阅变更后将返回的 `sha256` 放入 `write_file.expected_sha256`。若文件变化，重新读取再决定如何合并。此检查无法代替版本控制或跨进程锁。

## 实验与进程

| 工具 | 输入和结果 |
| --- | --- |
| `run_python` | `script` 为相对路径或 `module:包名`，`args` 逐项传入。指定 `conda_env`，默认隐藏 GPU，超时 60 秒，可设 1 至 120 秒，保留最后 64 KiB |
| `start_training` | 必须提供明确的 `gpus` 编号数组，默认门槛为 4096 MiB 和 15%。设置 `CUDA_VISIBLE_DEVICES` 后后台运行，返回 `job_id` |
| `list_jobs` | 查看每个项目最近 30 条托管记录及该 SSH 账号相关进程。进程归属需人工核实 |
| `read_logs` | 在 `job_id` 和项目内 `path` 中选一项。默认最后 100 行，上限 500 行或 64 KiB |
| `list_processes` | 列出指定项目下的候选进程、父 PID 和控制资格，用 `offset` 翻页 |
| `inspect_process` | 正整数 `pid` 或托管的 `job_id` 二选一。默认 `scope="tree"`，也可用 `single`。返回成员和 `snapshot` |
| `pause_job` | 确认后向符合条件的成员发送 SIGSTOP。显存通常仍被占用，分布式任务可能超时 |
| `resume_job` | 重新检查并以新快照发送 SIGCONT，注意原先就已暂停的成员 |
| `terminate_job` | 明确确认后发送 SIGTERM。仅在用户要求强制终止且重新审批时用 `force=true`。强制退出可能丢失训练进度 |

**训练任务示例**　以下参数会实际运行代码。在可信项目确认脚本、环境、入口参数和卡号后使用 `start_training`。

```json
{
  "server": "gpu-lab",
  "project": "vision-demo",
  "script": "train.py",
  "conda_env": "vision",
  "gpus": [0, 1],
  "args": ["--epochs", "2"],
  "min_free_mib": 24576,
  "max_utilization": 10
}
```

`submitted` 仅表示已提交。用 `list_jobs` 和 `read_logs` 验证启动。多卡训练需要训练代码本身支持。需要控制时，先用 `inspect_process` 核对完整目标，再原样传入 `server`、`project`、`scope`、目标编号和 `snapshot`。成员或身份发生变化会被拒绝。操作后检查 `verified` 和各成员状态，不能假定其他调度器不会重启程序。

## Codex 交互会话

| 工具 | 输入和结果 |
| --- | --- |
| `start_codex` | 在已登记项目新建持久对话，`prompt` 必填，最多 12000 字符。`title` 可选，单行最多 100 字符。默认 `read-only`，可选 `workspace-write` |
| `list_codex_threads` | 精确匹配项目根。默认 15 条，`limit` 为 1 至 30，`offset` 为 0 至 180。返回标题和完整 UUID |
| `codex_thread_status` | 查询加载、排队、最近一轮和 `goal.snapshot`。`include_goal_objective=true` 会请求读取目标原文 |
| `codex_thread_reply` | 经确认，读取最近三轮中最新一条已保存的助手消息，最多 8000 个字符。核对轮次，避免误用旧回复 |
| `send_codex_message` | 经确认向选定的 `thread_id` 发送 `message`，最多 8000 个字符。沿用当前线程权限 |
| `set_codex_goal` | 为已加载的会话创建、追加或替换目标。每次都需确认。目标总长最多 4000 个字符 |

**新建会话**　调用 `start_codex`。

```json
{
  "server": "gpu-lab",
  "project": "vision-demo",
  "title": "评估流程复核",
  "prompt": "只读检查验证集的采样和指标计算，列出文件位置与依据。",
  "mode": "read-only",
  "display": "auto"
}
```

- `display` 可选 `auto`、`terminal` 或 `none`。最后一项只跳过打开窗口，首条提示仍会提交并可能消耗模型额度。
- 检查 `initial_turn`、`listed`、`thread_id` 和实际 `mode`。服务可能将写权限降为只读。`ui.state=open_requested` 表示已请求打开，`open_failed` 时可手动使用 `ui.resume_command`。
- 若首轮状态不明，先查同一 UUID。丢失回执时使用 `list_codex_threads`，由用户选定目标。重复调用会另建线程。

**继续对话**　`delivery="queue"` 为默认值，未加载时留待恢复。`live` 仅向当前服务加载的对话提交，运行中会排队。`resume` 仅用于用户明确授权重新打开的已关闭对话。排队不保证执行或回复。其他客户端可能使用独立服务。

**修改目标**　`mode="create"` 仅在无目标时可用，须指定 `token_budget`，范围 1000 到 500000。`append` 只填追加内容，`replace` 填全部新内容。两者均需把最新 `goal.snapshot` 传为 `expected_goal_snapshot`。省略预算沿用原值。修改正文会重置该目标的用量统计，活跃目标保持活跃，其他目标设为暂停。写入前后会核对状态。避免同时在其他客户端编辑，核验失败不要自动重试。

## Codex 限时后台任务

| 工具 | 输入和结果 |
| --- | --- |
| `codex_status` | 查询 CLI 是否可用、登录状态和后台任务网络途径。交互线程使用已有服务的网络 |
| `start_codex_task` | 仅用于单次、独立、无窗口的 CLI 作业。`prompt` 最多 12000 个字符。默认 20 分钟，`minutes` 可为 1 至 120，返回 `task_id` |
| `list_codex_tasks` | 查询本安装近期最多 30 条后台记录，可按主机和项目筛选 |
| `codex_result` | 输入 `task_id`，查看状态、活动和最终答复，最多保留 50000 个字符 |
| `cancel_codex` | 申请取消本服务提交的后台任务。通过 `codex_result` 核验，已产生的文件更改会保留 |

`job_id` 属于训练，`thread_id` 属于持久对话，`task_id` 属于限时 CLI 作业。三者不可混用。
