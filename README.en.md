# Remote GPU Manager MCP

Manage Linux GPU experiments over SSH from a Windows desktop. Ask an MCP client to find available GPUs, inspect a project, launch a training script and report progress. Optionally open a persistent Codex thread for the same project.

[中文](README.md) · [Configuration (中文)](docs/configuration.md) · [Tool reference (中文)](docs/tools.md) · [Security](SECURITY.md) · [Contributing](CONTRIBUTING.md) · [MIT](LICENSE)

**Example prompt**

> Check all configured hosts for two GPUs on the same machine with at least 24 GiB free each and at most 10% utilization. Show the host and GPU indices. Wait for me to select a machine before starting anything.

The local Python server speaks MCP over stdio. Windows OpenSSH streams a short-lived Python helper to each remote host. GPU and file tools require no remote MCP installation, model credentials or inbound MCP port. The optional Codex integration uses the Codex installation on the selected machine.

> The repository is named **remote-gpu-manager-mcp**. The MCP server ID remains **ssh-gpu** for compatibility with existing client configurations.

## Quick start

Use Windows 10 or 11, PowerShell, 64-bit Python 3.12 and the built-in OpenSSH client. Run these commands in the extracted directory containing `server.py`. Installing dependencies needs Internet access. The initial checks are offline.

```powershell
python -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install -r requirements.lock
& $py -I -B -X utf8 init_config.py
& $py -I -B -X utf8 check.py
```

Expect `ssh-gpu 28 tools` and `0 SSH aliases`. Repeating initialization preserves existing files. `requirements.txt` lists direct dependencies and `requirements.lock` pins the Windows test environment.

### Add a host

Create a working alias in `$HOME\.ssh\config` using your own host and user.

```sshconfig
Host gpu-lab
    HostName compute.example.org
    User researcher
    IdentityFile ~/.ssh/id_ed25519
    IdentitiesOnly yes
```

Connect manually and verify the host fingerprint with your administrator. Confirm that `ssh -o BatchMode=yes -o StrictHostKeyChecking=yes gpu-lab "whoami"` works. A key or agent must allow unattended login.

Edit the generated `servers.json` using [servers.example.json](servers.example.json). This example grants access to the direct child directory `/srv/research/vision-demo`.

```json
{
  "gpu-lab": {
    "root": "/srv/research",
    "projects": ["vision-demo"],
    "conda": ["/opt/miniconda3"]
  }
}
```

Use canonical Linux paths. Do not put credentials in configuration files. The remote host needs `/usr/bin/python3`, `/usr/bin/nvidia-smi` for GPU queries and `/usr/bin/git` for Git checks. Omit `conda` if you do not use the script tools. `check.py --live` makes read-only SSH requests to **every configured host** to check project directories, environments and GPU availability.

### Connect a desktop client

For Antigravity, launch the desktop app once and check that `$HOME\.gemini\config` exists. Registration adds one entry to the current user's MCP configuration. Conflicting entries are preserved and cause the script to stop.

```powershell
& $py -I -B -X utf8 init_config.py
& $py -I -B -X utf8 check.py --live
& $py -I -B -X utf8 register.py
& $py -I -B -X utf8 check.py --registered
```

Reload **Plugins → Installed → MCP Servers → ssh-gpu** if needed. Ask the client to call `list_servers`, then `gpu_status`. The former lists configuration only.

For other stdio clients, adapt these absolute paths to your extraction folder.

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

**Approval model.** By default, sensitive operations require a Windows dialog on an interactive desktop. Dialogs and hook explanations are currently in Chinese. Antigravity users can optionally run `register_review.py` with the same interpreter flags, then `check.py --hook`. The hook can automatically approve ordinary reads, downloads to unused filenames and restricted new text files. Other changes follow client permissions. Termination, sensitive conversation access and goal edits explicitly request confirmation. See [the approval table](docs/configuration.md#审批与自动审查).

## Tool map

| Workflow | Tools |
| --- | --- |
| Discovery | `list_servers`, `gpu_status`, `list_files`, `git_status` |
| Project files | `read_file`, `write_file`, `upload_file`, `download_file` |
| Experiments | `run_python`, `start_training`, `list_jobs`, `read_logs` |
| Process control | `list_processes`, `inspect_process`, `pause_job`, `resume_job`, `terminate_job` |
| Codex conversations | `start_codex`, `list_codex_threads`, `codex_thread_status`, `codex_thread_reply`, `send_codex_message`, `set_codex_goal` |
| Codex CLI jobs | `codex_status`, `start_codex_task`, `list_codex_tasks`, `codex_result`, `cancel_codex` |

- Transfer files via `exchange/`. Downloads never overwrite. Replacing a remote file requires the current SHA-256 returned by `read_file`.
- `run_python` runs for at most 120 seconds. `start_training` needs explicit GPU indices and returns a `job_id`. GPU checks do not reserve hardware. Refresh the process snapshot before any control action. Paused jobs typically keep their VRAM.
- `start_codex` submits the first prompt and returns a persistent `thread_id`. Local Windows projects open in Codex Desktop. Remote projects open in Windows Terminal via SSH. Use `display="none"` to skip opening a window. A launch request does not prove that the viewer connected. Check the UUID before retrying.
- Interactive threads require a compatible, authenticated Codex CLI and shared [App Server](https://developers.openai.com/codex/app-server/). For remote terminal attachment, install the executable at `~/.local/bin/codex`. For local tasks, use `server="local"` and `project="scratch"` or an entry in `local_projects.json`.
- `start_codex_task` runs a separate ephemeral job and returns a `task_id`. Temporary forwarding is off by default. Only enable it for a trusted host after reading [the proxy notes](docs/configuration.md#可选代理).
- Use `tests/run.py` for isolated Windows checks and `scripts/build_release.py` to create a source-only archive. Both accept the same `-I -B -X utf8` flags as above.

**Security.** Use a dedicated unprivileged account and trusted projects. Approved scripts execute with SSH account privileges and can access resources outside the project. A project allowlist is not an OS sandbox. Never upload your configured working directory or include prompts, paths and logs in public bug reports. See [SECURITY.md](SECURITY.md).

To remove the integration, wait for background jobs to finish, remove only `ssh-gpu-review` from `hooks.json` and `mcpServers.ssh-gpu` from `mcp_config.json` in `$HOME\.gemini\config`, then reload the client. Removing the bridge does not terminate detached remote training.

Released under the [MIT License](LICENSE). Independent project, unaffiliated with Google, OpenAI or NVIDIA.
