"""开发环境启动入口：在 backend 目录下执行  python run.py 即可（默认端口 8000）。

端口占用处理：
- 端口空闲：正常启动；
- 端口上是本项目已有的后端（/health 返回本项目名称）：默认友好提示「已在运行」并直接退出，不报绑定错误；
- 加 --restart：自动结束旧的本项目后端实例并重新启动（「启动后端.cmd」「重启后端.cmd」默认使用）；
- 端口被其它程序占用：不误杀它，打印占用进程 PID 与处理建议。

其他可选参数：--port 8001 指定端口；环境变量 RELOAD=1 开启 uvicorn 热重载（默认关闭，单进程更稳定）。
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

# 无论从哪个工作目录/快捷方式启动，都定位到本文件所在的 backend 目录，
# 使项目整体复制到任意路径或主机后仍可正常导入 app、读取 backend/.env。
_BACKEND_DIR = Path(__file__).resolve().parent
os.chdir(_BACKEND_DIR)
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

import uvicorn

from app.config import get_settings

HOST = "127.0.0.1"
DEFAULT_PORT = 8000


def port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.4)
        return sock.connect_ex((host, port)) == 0


def probe_our_backend(host: str, port: int, timeout: float = 1.5) -> dict | None:
    """若端口上运行的是本项目后端（/health 正常且 app 名称一致），返回健康信息。"""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://{host}:{port}/health", timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if resp.status == 200 and data.get("status") == "ok" and data.get("app") == get_settings().app_name:
                return data
    except Exception:
        pass
    return None


def find_port_pids(port: int) -> list[int]:
    """查找监听指定端口的进程 PID（Windows 用 netstat，其它系统尝试 lsof）。"""
    pids: set[int] = set()
    if os.name == "nt":
        try:
            out = subprocess.run(
                ["netstat", "-ano", "-p", "tcp"],
                capture_output=True, text=True, errors="replace", timeout=8,
            ).stdout
        except Exception:
            return []
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[0].upper() == "TCP" and parts[3].upper() == "LISTENING":
                if parts[1].rsplit(":", 1)[-1] == str(port):
                    try:
                        pids.add(int(parts[4]))
                    except ValueError:
                        pass
    else:
        try:
            out = subprocess.run(
                ["lsof", "-t", f"-iTCP:{port}", "-sTCP:LISTEN"],
                capture_output=True, text=True, timeout=5,
            ).stdout
            pids.update(int(x) for x in out.split() if x.strip().isdigit())
        except Exception:
            pass
    return sorted(pids)


def kill_pid(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True, text=True, errors="replace", timeout=12,
        )
    else:
        os.kill(pid, signal.SIGTERM)


def wait_port_free(host: str, port: int, timeout: float = 8.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not port_in_use(host, port):
            return True
        time.sleep(0.25)
    return not port_in_use(host, port)


def main() -> int:
    parser = argparse.ArgumentParser(description="LLM 学习助手后端启动器")
    parser.add_argument("--host", default=HOST)
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", str(DEFAULT_PORT))))
    parser.add_argument("--restart", action="store_true", help="若端口上是本项目旧后端，先结束它再启动")
    args = parser.parse_args()
    host, port = args.host, args.port

    if port_in_use(host, port):
        health = probe_our_backend(host, port)
        pids = find_port_pids(port)
        if health:
            if not args.restart:
                print(f"[提示] 端口 {port} 上已有本项目后端在运行（{health.get('app')}，PID {', '.join(map(str, pids)) or '未知'}），无需重复启动。")
                print("       直接访问 http://localhost:5173 即可；若需重启加载最新代码，请双击「重启后端.cmd」或运行：python run.py --restart")
                return 0
            if not pids:
                print(f"[错误] 检测到旧后端在运行，但无法确定占用端口 {port} 的进程 PID，请手动结束旧进程后重试。")
                return 1
            print(f"[重启] 端口 {port} 上是本项目旧后端（PID {', '.join(map(str, pids))}），正在自动结束旧实例并重启…")
            for pid in pids:
                if pid == os.getpid():
                    continue
                try:
                    kill_pid(pid)
                except Exception as e:
                    print(f"  结束 PID {pid} 失败：{e}")
            if not wait_port_free(host, port):
                print(f"[错误] 旧后端未能释放端口 {port}，请稍后重试或手动结束占用进程（netstat -ano | findstr :{port}）。")
                return 1
            print(f"[重启] 端口 {port} 已释放，正在启动新的后端实例…")
        else:
            print(f"[错误] 端口 {port} 已被其它程序占用（PID {', '.join(map(str, pids)) or '未知'}），为安全起见不会自动结束它。")
            print(f"       请关闭占用该端口的程序；或临时换端口运行：python run.py --port {port + 1}")
            return 1

    reload_enabled = os.getenv("RELOAD", "0") == "1"
    try:
        uvicorn.run("app.main:app", host=host, port=port, reload=reload_enabled)
    except KeyboardInterrupt:
        pass
    except OSError as e:
        if "10048" in str(e) or "address already in use" in str(e).lower():
            print(f"[错误] 端口 {port} 仍被占用，请运行 python run.py --restart 重试。")
            return 1
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
