# 贡献与发布 · Contributing

欢迎提交针对具体问题的小改动。请写明使用场景、复现步骤、边界条件和测试结果。文档示例使用虚构主机和项目。安全问题按 [SECURITY.md](SECURITY.md) 私下报告。

## 代码导航

| 位置 | 职责 |
| --- | --- |
| `server.py`、`settings.py` | Windows stdio 入口、工具注册、参数与配置校验 |
| `worker.py`、`process_control.py` | 一次性 Linux 辅助程序、GPU、文件、训练和进程控制 |
| `thread_bridge.py` | 与本机或远程现有 Codex 服务通信 |
| `codex_agent.py`、`codex_tasks.py` | 后台 CLI、任务记录、取消和可选的临时代理 |
| `antigravity_host.py`、`antigravity_review.py`、`review_prompt.py` | 客户端识别、审批规则与长文本确认 |
| `init_config.py`、`register.py`、`register_review.py` | 首次初始化、服务注册和可选的钩子注册 |

Windows 入口用隔离模式加载本地模块。发送给 Linux 的多个 Python 文件会按固定顺序拼接，请保持这些组件仅依赖标准库，避免在共享命名空间中覆盖函数。调整工具时同步更新工具声明、审批分类、`check.py`、测试和两份 README。

## Windows 测试

使用 Python 3.12。`tests/run.py` 把公开源码和虚构配置放进临时目录，测试零主机与多主机配置、工具发现、审批、进程快照、文件校验和界面启动参数。默认不连接 SSH，不需要真实模型或 GPU。请勿将测试文件逐个当作服务入口运行。

```powershell
python -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install -r requirements.lock
& $py -m pip check
& $py -I -B -X utf8 tests/run.py
```

可选的 `tests/run.py --codex` 还需要已安装的 Codex 二进制和本机回环端口。测试使用临时配置与模拟响应，检查持久线程、第二轮消息和服务重启后的读取。自动打开窗口由模拟启动器验证。`check.py --live` 会连接实际配置中的 SSH 主机，属于额外的人工选用检查。

## Linux 测试

在具备 `/proc` 的独立 Linux 测试环境执行。该用例会在临时目录创建短时父子进程，只针对这些测试进程验证暂停、恢复和终止。无需 GPU、SSH 或 Codex。

```bash
python3 -IB tests/linux.py
```

## 构建与发布

```powershell
& $py -I -B -X utf8 scripts/build_release.py
Get-FileHash .\dist\remote-gpu-manager-mcp-2.4.0.zip -Algorithm SHA256
Get-Content .\dist\remote-gpu-manager-mcp-2.4.0.zip.sha256
```

1. 在干净副本运行测试，审阅变更内容和依赖版本。若更新依赖，在干净的 Windows Python 3.12 虚拟环境生成并检查 `requirements.lock`。
2. 构建脚本仅收录 `FILES` 中的公开文件，固定 ZIP 内文件顺序和时间，生成校验文件并回读归档。新增公共文件时显式加入列表。白名单不能识别误写进源码或文档的私人数据。
3. 首次发布建议从解压后的公开包创建新仓库。检查所有待提交文件和提交作者信息，避免携带历史记录、真实配置、测试输出或路径。不要直接压缩平时运行的工作目录。
4. 确认 `LICENSE` 中的署名，复核 README 的快速开始命令。仅在准备好后自行创建公开仓库和发布版本。

## English

Keep changes focused and include a synthetic reproducer. Run the Windows checks above in a clean virtual environment. The optional Codex check uses a temporary profile and a loopback stub. Run the Linux process suite only on a disposable Linux host. Do not attach secrets or production logs. Add intended new public files to the release manifest in `scripts/build_release.py`, inspect the resulting archive and verify its SHA-256 digest.
