"""Validate user-owned settings shared by the server and the optional review hook."""

import json
import re
from pathlib import Path


def unique_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("Duplicate JSON key: " + key)
        obj[key] = value
    return obj


def load_object(path):
    if not path.is_file() or path.is_symlink():
        raise ValueError(f"Missing or linked {path.name}. Run init_config.py first.")
    obj = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_keys)
    if not isinstance(obj, dict):
        raise ValueError(f"Expected a JSON object in {path.name}")
    return obj


def valid_port(port):
    return type(port) is int and 1 <= port <= 65535


def load_servers(base):
    servers = load_object(base / "servers.json")
    seen = set()
    for name, spec in servers.items():
        alias = name.lower()
        if (
            not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", name)
            or alias in {"all", "local"}
            or alias in seen
        ):
            raise ValueError("Invalid, reserved or duplicate SSH alias: " + name)
        seen.add(alias)
        if (
            not isinstance(spec, dict)
            or not {"root", "projects"} <= spec.keys()
            or spec.keys() - {"root", "projects", "conda", "remote_proxy_port", "temporary_proxy"}
        ):
            raise ValueError(f"{name}: check keys against servers.example.json")
        if not isinstance(spec.setdefault("conda", []), list):
            raise ValueError(f"{name}: conda must be an array of absolute paths")
        for path in [spec["root"], *spec["conda"]]:
            if (
                not isinstance(path, str)
                or not re.fullmatch(r"/[A-Za-z0-9_./-]+", path)
                or any(part in ("", ".", "..") for part in path.split("/")[1:])
                or path in {"/home", "/root"}
            ):
                raise ValueError(f"{name}: use canonical absolute Linux paths without a trailing slash")
        projects = spec["projects"]
        if (
            not isinstance(projects, list)
            or any(
                not isinstance(p, str)
                or not re.fullmatch(r"\w[\w .+-]{0,99}", p)
                or p.endswith((" ", "."))
                for p in projects
            )
            or len(set(projects)) != len(projects)
        ):
            raise ValueError(f"{name}: projects must contain unique direct child directory names")
        if "remote_proxy_port" in spec and not valid_port(spec["remote_proxy_port"]):
            raise ValueError(f"{name}: invalid remote_proxy_port")
        if "temporary_proxy" in spec:
            proxy = spec["temporary_proxy"]
            if (
                not isinstance(proxy, dict)
                or set(proxy) != {"expected_host", "local_port"}
                or not valid_port(proxy["local_port"])
                or not isinstance(proxy["expected_host"], str)
                or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}", proxy["expected_host"])
            ):
                raise ValueError(f"{name}: temporary_proxy requires expected_host and local_port")
    return servers


def load_projects(base):
    approved = {}
    for name, value in load_object(base / "local_projects.json").items():
        if (
            not re.fullmatch(r"\w[\w .+-]{0,99}", name)
            or not isinstance(value, str)
            or not value
            or (value != "local-workspace" and not Path(value).is_absolute())
        ):
            raise ValueError("Use a project name and an absolute path or local-workspace")
        raw = base / value
        path = raw.resolve()
        if (
            not path.is_dir()
            or raw.is_symlink()
            or raw.is_junction()
            or path == Path.home().resolve()
            or path == path.parent
            or path == base
            or path in base.parents
            or (base in path.parents and path != base / "local-workspace")
        ):
            raise ValueError(f"Check directory of local project {name}")
        approved[name] = path
    return approved
