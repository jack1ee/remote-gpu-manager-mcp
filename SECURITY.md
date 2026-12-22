# 安全说明 · Security

[配置参考](docs/configuration.md) · [贡献指南](CONTRIBUTING.md)

## 信任边界

Remote GPU Manager MCP 面向单用户、交互式的 Windows 桌面。仅在自己有权管理的机器上使用。使用独立、无特权的 Linux 账号和已审阅的项目。安装目录、SSH 配置、代理、MCP 客户端和运行中的 Codex 服务都必须可信。不要将 stdio 服务直接包装成公开网络端点。

- **代码执行**　文件工具对路径和部分敏感文件做检查。允许执行的 Python 脚本、依赖包和模块仍可使用 SSH 账号的系统权限。只有操作系统权限、隔离环境或调度系统能够提供相应的强制隔离。批准前检查实际入口、导入和参数。
- **资料外发**　文件、日志和回复可能包含机密或误导性指令。只读调用也会把结果返回给客户端。Codex 可能把提示词和项目内容发送给模型服务。选择项目、线程、权限和预算后再批准。请勿在提示词、命令行或日志中放入密钥。
- **共享 GPU**　检查资源不会锁卡。确认 PID 归属、入口、工作目录和成员树。同一账号可能对应多个人。暂停可能导致分布式通信超时，终止不保证写出断点，独立调度器可能重新启动进程。遇到未核实的操作时先检查状态。
- **代理**　临时端口转发仅用于显式配置并确认的后台 Codex 任务。即使绑定回环，其他本机用户也可能访问。请确认远程 SSH 策略仅允许回环转发。不要为不可信主机配置代理。
- **审批**　可选钩子依赖受信任客户端执行权限决策。预审记录使用参数摘要和短时匹配，无法防御同一账号下恶意修改代码或配置的程序。不要绕过或自动点击确认框。
- **本机持久化**　`activity.jsonl`、`review.sqlite3`、`codex-tasks/`、`local-workspace/` 和 `exchange/` 均可能包含隐私数据。远端训练记录位于项目的 `.ssh-gpu-mcp/`。注册脚本写入的客户端配置备份也可能含有其他服务的凭据。按自己的数据保留策略管理这些文件。

## 报告问题

若仓库已开启 GitHub 私密漏洞报告，请使用 **Security → Report a vulnerability**。若未启用，请先询问维护者的私密联系方式。公开 Issue 只写不敏感的问题类别。请私下提供版本、操作系统、可复现的最小虚构配置、预期行为和实际现象。切勿附上真实密钥、主机信息、聊天正文或未经清理的日志。

## English

Use a trusted single-user Windows desktop and dedicated unprivileged SSH accounts. The client, local files, SSH settings, proxy and Codex installation are part of the trust boundary. Approved scripts can act with the full permissions of the SSH account. Project path filtering cannot isolate executable code. Read operations may return sensitive data. Inspect prompts, permissions and process ownership before approving actions. Shared loopback proxies may be accessible to other users.

Use GitHub private vulnerability reporting if enabled. Otherwise request a private contact first. Provide a synthetic reproducer and version details privately. Keep credentials, hostnames, prompts, real configuration and raw logs out of public issues.
