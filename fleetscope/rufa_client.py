"""Short-lived, local Rufa MCP transport. No network, accounts or write tools."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import threading
import tomllib
from pathlib import Path

from . import VERSION

EXE_SHA = "f941628055d4146c0dc61a650c499efa0984ccda8daa60543556a8aec04847e0"
DLL_SHA = "6e43c8b4590409580980a8a4f1e56e0fdecb46e87ed22ddf4d18dff4681fd6bf"
DB_SHA = "e3423404553e706cb8d63c2a10310cea4cb262953e4ef25bccd497f970f1c52f"
ALLOWED = frozenset(
    {
        "describe_environment",
        "derive_fit",
        "evaluate_local_fits",
        "inspect_catalog_item",
        "export_fit",
        "release_workspace",
    }
)
TIMEOUT = 25


class RufaError(ValueError):
    pass


def discover() -> tuple[str, str]:
    base = (
        Path(sys.executable).parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent.parent
    )
    installs = [
        Path("G:/Rufa/zh-CN-7afc6ee"),
        base / "Rufa-zh-CN" / "windows",
        base / "Rufa",
        base.parent.parent / "Rufa-zh-CN" / "windows",
    ]
    dbs = [Path("G:/Rufa/v0.1.0/eve.db"), *(d / "eve.db" for d in installs)]
    return (
        next((str(d / "rufa.exe") for d in installs if (d / "rufa.exe").is_file()), ""),
        next((str(db) for db in dbs if db.is_file()), ""),
    )


def local_file(text: str) -> Path:
    p = Path(text)
    if not p.is_absolute() or str(p).startswith(("\\\\", "//")):
        raise RufaError("请选择本机文件的完整路径。")
    try:
        p = p.resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as exc:
        raise RufaError("找不到本机文件，请重新选择。") from exc
    if str(p).startswith(("\\\\", "//")) or not p.is_file():
        raise RufaError("只支持本机普通文件。")
    return p


def read_connection(file: str) -> tuple[str, str]:
    """Take only the two local paths. Never inherit env, shell, extra flags or credentials."""
    path = local_file(file)
    if path.suffix.casefold() not in (".toml", ".json"):
        raise RufaError("请选择 Rufa 的 MCP JSON 或 TOML 配置。")
    with path.open("rb") as stream:
        raw = stream.read(262145)
    if len(raw) > 262144:
        raise RufaError("连接文件过大，请仅保留 Rufa 的 MCP 配置段。")
    try:
        text = raw.decode("utf-8-sig")
        data = (tomllib.loads if path.suffix.casefold() == ".toml" else json.loads)(text)
    except (ValueError, RecursionError) as exc:
        raise RufaError("连接文件格式有误。") from exc
    servers = data.get("mcpServers", data.get("mcp_servers", {})) if isinstance(data, dict) else {}
    if isinstance(servers, dict):
        for key in ("rufa_zh", "rufa"):
            config = servers.get(key)
            if not isinstance(config, dict):
                continue
            app, args = config.get("command"), config.get("args")
            if not isinstance(app, str) or Path(app).name.casefold() != "rufa.exe":
                continue
            if not isinstance(args, list) or not all(isinstance(arg, str) for arg in args):
                continue
            if "mcp" not in args or args.count("--eve-db") != 1 or args[-1] == "--eve-db":
                continue
            db = args[args.index("--eve-db") + 1]
            if Path(db).name.casefold() == "eve.db":
                return str(local_file(app)), str(local_file(db))
    raise RufaError("没有找到含本机 rufa.exe 与 --eve-db 的 rufa 或 rufa_zh 配置。")


def verify_runtime(exe: str, db: str) -> tuple[Path, Path]:
    if not exe or not db:
        raise RufaError("未找到 Rufa 中文版和 eve.db。可指定本机安装，或直接读入 Stats 统计文本。")
    app = local_file(exe)
    data = local_file(db)
    for path, sha in ((app, EXE_SHA), (app.with_name("rufa.dll"), DLL_SHA), (data, DB_SHA)):
        if not path.is_file():
            raise RufaError(f"缺少 {path.name}，请检查 Rufa 安装。")
        with path.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != sha:
            raise RufaError(
                f"{path.name} 版本不匹配。请使用 Rufa 中文版 7afc6ee 和 Pyfa 2.71.0 数据库，或读入 Stats。"
            )
    return app, data


def issue_text(issue) -> str:
    if isinstance(issue, dict):
        return (
            " · ".join(str(issue[k]) for k in ("code", "detail", "message") if issue.get(k))[:520]
            or "未知问题"
        )
    return str(issue)[:520] if issue else "未返回可用结果"


class Client:
    def __init__(self, exe: str, db: str, cancelled=lambda: False):
        self.exe = exe
        self.db = db
        self.cancelled = cancelled
        self.closed = threading.Event()
        self.expired = False
        self.seq = 0

    def __enter__(self):
        app, db = verify_runtime(self.exe, self.db)
        if self.cancelled():
            raise RufaError("已取消")
        self.proc = subprocess.Popen(
            [str(app), "--lang", "zh-CN", "mcp", "--eve-db", str(db)],
            cwd=str(app.parent),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.guard = threading.Thread(target=self._guard, daemon=True)
        self.guard.start()
        try:
            self.request(
                "initialize",
                {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "FleetScope", "version": VERSION},
                },
            )
            self.request("notifications/initialized", {}, notify=True)
            env = self.call("describe_environment")
            impl = env.get("implementation", {})
            if (
                impl.get("rufa_version") != "0.1.0"
                or impl.get("pyfa", {}).get("eve_db_sha256") != DB_SHA
                or env.get("local_fitting", {}).get("tool") != "evaluate_local_fits"
            ):
                raise RufaError("Rufa 返回的版本、数据库或配装能力不匹配。")
            self.environment = env
            return self
        except BaseException:
            self.close()
            raise

    def _guard(self):
        import time

        deadline = time.monotonic() + TIMEOUT
        while not self.closed.wait(0.10):
            if self.cancelled() or time.monotonic() >= deadline:
                self.expired = True
                if self.proc.poll() is None:
                    self.proc.kill()
                return

    def close(self):
        self.closed.set()
        self.guard.join(timeout=0.5)
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=2)
        finally:
            self.proc.stdout.close()

    def __exit__(self, *args):
        self.close()

    def request(self, method, params, notify=False):
        if self.cancelled():
            raise RufaError("已取消")
        self.seq += 1
        packet = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            packet["id"] = self.seq
        try:
            self.proc.stdin.write((json.dumps(packet, ensure_ascii=False, allow_nan=False) + "\n").encode())
            self.proc.stdin.flush()
            if notify:
                return None
            while True:
                raw = self.proc.stdout.readline(4_194_305)
                if not raw or len(raw) > 4_194_304:
                    raise RufaError(
                        "Rufa 响应超时或已取消。" if self.expired else "Rufa 输出中断或超出大小限制。"
                    )
                response = json.loads(raw)
                if response.get("id") != self.seq:
                    continue
                if "error" in response:
                    raise RufaError(issue_text(response["error"]))
                return response["result"]
        except (OSError, KeyError, json.JSONDecodeError, UnicodeError) as exc:
            raise RufaError("无法读取 Rufa 响应，请检查本机程序和数据库。") from exc

    def call(self, name: str, **args):
        if name not in ALLOWED or "path" in args:
            raise RufaError("未启用此 Rufa 操作。")
        result = self.request("tools/call", {"name": name, "arguments": args})
        data = result.get("structuredContent")
        if data is None:
            text = next(
                (item["text"] for item in result.get("content", []) if item.get("type") == "text"), ""
            )
            try:
                data = json.loads(text)
            except (json.JSONDecodeError, RecursionError) as exc:
                raise RufaError(issue_text(text)) from exc
        if result.get("isError") or not isinstance(data, dict):
            raise RufaError(issue_text(data))
        return data
