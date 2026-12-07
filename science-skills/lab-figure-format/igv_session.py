#!/usr/bin/env python3
"""Zero-touch dynamic HPC tunnel & auto-wake local proxy for Click-a-Dot IGV.

Solves the non-fixed compute node / port / tunnel problem permanently for both
AI agents and scientists:

  - On ``iris``, ``igv_locus_server.py`` runs inside a lightweight ``cpushort``
    SLURM allocation (2 CPU, 8 GB, auto-exits after 30 min idle), binds to an
    OS-assigned free port (``0.0.0.0:0``), and writes a ``0600`` discovery file
    (``~/.cache/lab-igv/server.json``) with ``host``, ``port``, ``job_id``, and
    a per-session bearer ``token``.
  - On Mac, this tool attaches a dynamic local forward onto the existing
    passwordless ``iris`` SSH ControlMaster (``ssh -O forward -L ...``) and
    runs a tiny (~15 MB) local proxy on ``127.0.0.1:8765`` that:
      1. Injects ``X-IGV-Token`` transparently (blocking other cluster users).
      2. Routes multiple projects/figures through ONE shared tunnel via
         ``?config=/data1/greenbab/.../igv_tracks.json``.
      3. Auto-heals the forward after Mac sleep or compute-node rotation.
      4. Exposes ``/ensure`` so either an AI agent (``igv_session.py up``) OR
         a browser button ("Wake iris") brings the cluster worker online with
         zero manual terminal commands.

Commands (for AI agents or optional launchd install):
  igv_session.py up [--config /data1/greenbab/.../igv_tracks.json]
  igv_session.py status
  igv_session.py stop
  igv_session.py proxy              # foreground local proxy (used by launchd)
  igv_session.py install            # start proxy automatically at Mac login
  igv_session.py uninstall
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

DEFAULT_PROXY_PORT = 8765
DEFAULT_TUNNEL_PORT = 18765
DEFAULT_IRIS_HOST = "iris"
DEFAULT_PARTITION = "cpushort"
DEFAULT_TIME = "02:00:00"
DEFAULT_IDLE_TIMEOUT = 1800
REMOTE_DISCOVERY = "~/.cache/lab-igv/server.json"
REMOTE_SERVER_SCRIPT = "~/projects/llm_configs/science-skills/lab-figure-format/igv_locus_server.py"
REMOTE_PYTHON = "/home/ahunos/miniforge3/envs/snakemake/bin/python"
LOCAL_STATE_DIR = Path.home() / ".cache" / "lab-igv"
LOCAL_TUNNEL_FILE = LOCAL_STATE_DIR / "tunnel.json"
LOCAL_PROXY_PID = LOCAL_STATE_DIR / "proxy.pid"
LOCAL_PROXY_LOG = LOCAL_STATE_DIR / "proxy.log"
LAUNCHD_LABEL = "local.lab-igv-proxy"
LAUNCHD_PLIST = Path.home() / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"

_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _iris_env() -> dict[str, str]:
    env = dict(os.environ)
    env["IRIS_INSIDE"] = "1"
    return env


def _ensure_iris_master(iris_host: str = DEFAULT_IRIS_HOST) -> None:
    """Ensure the shared iris SSH ControlMaster is open without looping on bad auth."""
    chk = subprocess.run(
        ["ssh", "-O", "check", iris_host],
        env=_iris_env(),
        capture_output=True,
        text=True,
    )
    if chk.returncode == 0:
        return
    # Prefer `iris sh true` (uses Keychain cleanly and respects MSK lockout guard)
    iris_bin = _find_iris_bin()
    if iris_bin:
        r = subprocess.run([iris_bin, "sh", "true"], capture_output=True, text=True, timeout=25)
        if r.returncode != 0:
            msg = (r.stderr or r.stdout or "").strip()
            raise RuntimeError(f"iris connection failed (check VPN / run `iris auth` if needed): {msg}")
        return
    raise RuntimeError("iris shared connection is not open and `iris` command was not found on PATH.")


def _find_iris_bin() -> str | None:
    for cand in (
        Path.home() / ".local" / "bin" / "iris",
        Path("/usr/local/bin/iris"),
    ):
        if cand.exists() and os.access(cand, os.X_OK):
            return str(cand)
    import shutil
    return shutil.which("iris")


def _iris_run(remote_cmd: str, iris_host: str = DEFAULT_IRIS_HOST, timeout: int = 25) -> subprocess.CompletedProcess:
    _ensure_iris_master(iris_host)
    return subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", iris_host, remote_cmd],
        env=_iris_env(),
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _read_remote_discovery(iris_host: str = DEFAULT_IRIS_HOST) -> dict[str, Any] | None:
    r = _iris_run(f"cat {REMOTE_DISCOVERY} 2>/dev/null || true", iris_host=iris_host)
    txt = (r.stdout or "").strip()
    if not txt:
        return None
    try:
        return json.loads(txt)
    except Exception:
        return None


def _remote_job_alive(job_id: str, iris_host: str = DEFAULT_IRIS_HOST) -> bool:
    if not job_id:
        return False
    r = _iris_run(f"squeue -h -j {shlex.quote(str(job_id))} -o '%T' 2>/dev/null || true", iris_host=iris_host)
    st = (r.stdout or "").strip()
    return st in ("RUNNING", "PENDING", "CONFIGURING")


def _cancel_local_forward(iris_host: str = DEFAULT_IRIS_HOST) -> None:
    if not LOCAL_TUNNEL_FILE.exists():
        return
    try:
        old = json.loads(LOCAL_TUNNEL_FILE.read_text(encoding="utf-8"))
        spec = f"127.0.0.1:{old['tunnel_port']}:{old['remote_host']}:{old['remote_port']}"
        subprocess.run(
            ["ssh", "-O", "cancel", "-L", spec, iris_host],
            env=_iris_env(),
            capture_output=True,
            text=True,
        )
    except Exception:
        pass
    try:
        LOCAL_TUNNEL_FILE.unlink(missing_ok=True)
    except OSError:
        pass


def _open_local_forward(
    remote_host: str,
    remote_port: int,
    tunnel_port: int = DEFAULT_TUNNEL_PORT,
    iris_host: str = DEFAULT_IRIS_HOST,
) -> dict[str, Any]:
    _ensure_iris_master(iris_host)
    _cancel_local_forward(iris_host)
    spec = f"127.0.0.1:{tunnel_port}:{remote_host}:{remote_port}"
    r = subprocess.run(
        ["ssh", "-O", "forward", "-L", spec, iris_host],
        env=_iris_env(),
        capture_output=True,
        text=True,
    )
    if r.returncode != 0:
        raise RuntimeError(f"ssh -O forward failed for {spec}: {(r.stderr or r.stdout).strip()}")
    LOCAL_STATE_DIR.mkdir(parents=True, exist_ok=True)
    rec = {
        "tunnel_port": tunnel_port,
        "remote_host": remote_host,
        "remote_port": remote_port,
        "iris_host": iris_host,
        "opened_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    fd = os.open(str(LOCAL_TUNNEL_FILE), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(rec, fh, indent=2)
    return rec


def _probe_upstream(tunnel_port: int, token: str, timeout: float = 2.0) -> dict[str, Any] | None:
    req = urllib.request.Request(f"http://127.0.0.1:{tunnel_port}/health")
    if token:
        req.add_header("X-IGV-Token", token)
    try:
        with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
            if resp.status == 200:
                return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None
    return None


def _submit_iris_worker(
    *,
    config_path: str | None = None,
    genome: str = "mm39",
    partition: str = DEFAULT_PARTITION,
    walltime: str = DEFAULT_TIME,
    idle_timeout: int = DEFAULT_IDLE_TIMEOUT,
    iris_host: str = DEFAULT_IRIS_HOST,
) -> str:
    """Submit a lightweight SLURM worker running igv_locus_server.py on iris."""
    cfg_flag = f"--config {shlex.quote(config_path)}" if config_path else ""
    wrap_cmd = (
        f"mkdir -p ~/.cache/lab-igv && "
        f"rm -f {REMOTE_DISCOVERY} && "
        f"{REMOTE_PYTHON} {REMOTE_SERVER_SCRIPT} "
        f"--host 0.0.0.0 --port 0 --genome {shlex.quote(genome)} "
        f"{cfg_flag} "
        f"--discovery-file {REMOTE_DISCOVERY} "
        f"--idle-timeout {int(idle_timeout)}"
    )
    sbatch_cmd = (
        f"mkdir -p ~/.cache/lab-igv/logs && "
        f"sbatch --parsable "
        f"-J lab_igv_srv "
        f"-p {shlex.quote(partition)} "
        f"--cpus-per-task=2 --mem=8G --time={shlex.quote(walltime)} "
        f"-o ~/.cache/lab-igv/logs/igv_srv_%j.out "
        f"-e ~/.cache/lab-igv/logs/igv_srv_%j.err "
        f"--wrap={shlex.quote(wrap_cmd)}"
    )
    r = _iris_run(sbatch_cmd, iris_host=iris_host)
    if r.returncode != 0:
        raise RuntimeError(f"Failed to submit iris IGV worker: {(r.stderr or r.stdout).strip()}")
    job_id = (r.stdout or "").strip().split(";")[0].strip()
    if not job_id.isdigit():
        raise RuntimeError(f"Unexpected sbatch output: {r.stdout!r} {r.stderr!r}")
    return job_id


class SessionManager:
    """Thread-safe lifecycle manager for the remote iris worker + dynamic forward."""

    def __init__(
        self,
        *,
        iris_host: str = DEFAULT_IRIS_HOST,
        tunnel_port: int = DEFAULT_TUNNEL_PORT,
        partition: str = DEFAULT_PARTITION,
        walltime: str = DEFAULT_TIME,
        idle_timeout: int = DEFAULT_IDLE_TIMEOUT,
    ):
        self.iris_host = iris_host
        self.tunnel_port = tunnel_port
        self.partition = partition
        self.walltime = walltime
        self.idle_timeout = idle_timeout
        self._lock = threading.Lock()
        self.remote: dict[str, Any] | None = None

    def ensure_ready(
        self,
        *,
        config_path: str | None = None,
        genome: str = "mm39",
        wait_seconds: int = 45,
    ) -> dict[str, Any]:
        with self._lock:
            # Fast path: cached remote + live tunnel already responding
            if self.remote:
                h = _probe_upstream(self.tunnel_port, self.remote.get("token", ""), timeout=1.2)
                if h and h.get("ok"):
                    return {"remote": self.remote, "health": h, "reused": True}

            # Check if an existing iris worker is already alive on a compute node
            disc = _read_remote_discovery(self.iris_host)
            if disc and disc.get("host") and disc.get("port") and _remote_job_alive(str(disc.get("job_id", "")), self.iris_host):
                try:
                    _open_local_forward(disc["host"], int(disc["port"]), self.tunnel_port, self.iris_host)
                    h = _probe_upstream(self.tunnel_port, disc.get("token", ""), timeout=2.5)
                    if h and h.get("ok"):
                        self.remote = disc
                        return {"remote": disc, "health": h, "reused": True}
                except Exception:
                    pass

            # Submit a fresh cpushort compute-node worker and wait for discovery JSON
            job_id = _submit_iris_worker(
                config_path=config_path,
                genome=genome,
                partition=self.partition,
                walltime=self.walltime,
                idle_timeout=self.idle_timeout,
                iris_host=self.iris_host,
            )
            deadline = time.monotonic() + wait_seconds
            disc = None
            while time.monotonic() < deadline:
                cand = _read_remote_discovery(self.iris_host)
                if cand and str(cand.get("job_id", "")) == str(job_id) and cand.get("host") and cand.get("port"):
                    disc = cand
                    break
                if not _remote_job_alive(job_id, self.iris_host):
                    raise RuntimeError(f"iris SLURM job {job_id} exited before becoming ready (check ~/.cache/lab-igv/logs/igv_srv_{job_id}.err)")
                time.sleep(1.2)
            if not disc:
                raise TimeoutError(f"Timed out after {wait_seconds}s waiting for iris SLURM job {job_id} to start")

            _open_local_forward(disc["host"], int(disc["port"]), self.tunnel_port, self.iris_host)
            h = _probe_upstream(self.tunnel_port, disc.get("token", ""), timeout=3.0)
            if not h or not h.get("ok"):
                raise RuntimeError(f"Forward opened to {disc['host']}:{disc['port']} but /health failed")
            self.remote = disc
            return {"remote": disc, "health": h, "reused": False}

    def stop_remote(self) -> dict[str, Any]:
        with self._lock:
            cancelled_job = None
            disc = self.remote or _read_remote_discovery(self.iris_host)
            if disc and disc.get("job_id"):
                jid = str(disc["job_id"])
                _iris_run(f"scancel {shlex.quote(jid)} 2>/dev/null || true; rm -f {REMOTE_DISCOVERY}", iris_host=self.iris_host)
                cancelled_job = jid
            _cancel_local_forward(self.iris_host)
            self.remote = None
            return {"cancelled_job": cancelled_job}


def run_local_proxy(
    mgr: SessionManager,
    host: str = "127.0.0.1",
    port: int = DEFAULT_PROXY_PORT,
) -> ThreadingHTTPServer:
    """Run the lightweight localhost auto-wake & auth-injecting proxy for browsers."""

    class ProxyHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send_cors(self):
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Private-Network", "true")

        def do_OPTIONS(self):
            self.send_response(204)
            self._send_cors()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _reply_json(self, obj: dict[str, Any], status: int = 200):
            body = json.dumps(obj).encode("utf-8")
            self.send_response(status)
            self._send_cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _forward_to_upstream(self, path_and_query: str, accept_encoding: str) -> tuple[int, dict[str, str], bytes]:
            if not mgr.remote:
                raise ConnectionError("Upstream iris worker is sleeping")
            url = f"http://127.0.0.1:{mgr.tunnel_port}{path_and_query}"
            req = urllib.request.Request(url)
            if mgr.remote.get("token"):
                req.add_header("X-IGV-Token", mgr.remote["token"])
            if accept_encoding:
                req.add_header("Accept-Encoding", accept_encoding)
            with _NO_PROXY_OPENER.open(req, timeout=15) as resp:
                hdrs = {k.lower(): v for k, v in resp.headers.items()}
                return resp.status, hdrs, resp.read()

        def do_GET(self):
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)

            if parsed.path == "/health":
                if mgr.remote:
                    h = _probe_upstream(mgr.tunnel_port, mgr.remote.get("token", ""), timeout=1.0)
                    if h and h.get("ok"):
                        self._reply_json({
                            "ok": True,
                            "proxy": True,
                            "state": "live",
                            "node": mgr.remote.get("host"),
                            "job_id": mgr.remote.get("job_id"),
                            "genome": h.get("genome"),
                            "tracks": h.get("tracks", []),
                            "loaded_configs": h.get("loaded_configs", []),
                        })
                        return
                self._reply_json({
                    "ok": True,
                    "proxy": True,
                    "state": "sleeping",
                    "tracks": [],
                    "message": "Proxy ready; click Wake iris or query a locus to launch worker",
                })
                return

            if parsed.path == "/ensure":
                cfg = (qs.get("config") or [""])[0].strip() or None
                genome = (qs.get("genome") or ["mm39"])[0].strip()
                try:
                    info = mgr.ensure_ready(config_path=cfg, genome=genome)
                    self._reply_json({
                        "ok": True,
                        "proxy": True,
                        "state": "live",
                        "reused": info["reused"],
                        "node": info["remote"].get("host"),
                        "job_id": info["remote"].get("job_id"),
                        "tracks": info["health"].get("tracks", []),
                    })
                except Exception as exc:
                    self._reply_json({"ok": False, "state": "error", "error": str(exc)}, status=503)
                return

            if parsed.path in ("/window",) or parsed.path.startswith("/gallery/"):
                cfg = (qs.get("config") or [""])[0].strip() or None
                accept = self.headers.get("Accept-Encoding", "")
                for attempt in range(2):
                    try:
                        if not mgr.remote:
                            mgr.ensure_ready(config_path=cfg)
                        status, hdrs, body = self._forward_to_upstream(self.path, accept)
                        self.send_response(status)
                        self._send_cors()
                        for hk in ("content-type", "content-encoding", "x-cache", "cache-control"):
                            if hk in hdrs:
                                self.send_header(hk, hdrs[hk])
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    except urllib.error.HTTPError as he:
                        body = he.read()
                        self.send_response(he.code)
                        self._send_cors()
                        self.send_header("Content-Type", "application/json; charset=utf-8")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    except Exception as exc:
                        if attempt == 0:
                            mgr.remote = None
                            try:
                                mgr.ensure_ready(config_path=cfg)
                                continue
                            except Exception as exc2:
                                self._reply_json({"error": str(exc2)}, status=503)
                                return
                        self._reply_json({"error": str(exc)}, status=503)
                        return

            self._reply_json({"error": "Not found"}, status=404)

        def log_message(self, fmt, *args):
            if os.environ.get("IGV_SERVER_VERBOSE"):
                super().log_message(fmt, *args)

    srv = ThreadingHTTPServer((host, port), ProxyHandler)
    return srv


def _proxy_alive(port: int = DEFAULT_PROXY_PORT) -> dict[str, Any] | None:
    try:
        with _NO_PROXY_OPENER.open(f"http://127.0.0.1:{port}/health", timeout=1.2) as r:
            if r.status == 200:
                return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None
    return None


def _ensure_proxy_running(port: int, tunnel_port: int, iris_host: str) -> dict[str, Any]:
    h = _proxy_alive(port)
    if h and h.get("ok"):
        return h
    LOCAL_STATE_DIR.mkdir(parents=True, exist_ok=True)
    log_fh = open(LOCAL_PROXY_LOG, "a", encoding="utf-8")
    proc = subprocess.Popen(
        [
            sys.executable,
            str(Path(__file__).resolve()),
            "proxy",
            "--port", str(port),
            "--tunnel-port", str(tunnel_port),
            "--iris-host", iris_host,
        ],
        stdout=log_fh,
        stderr=log_fh,
        start_new_session=True,
    )
    LOCAL_PROXY_PID.write_text(str(proc.pid), encoding="utf-8")
    for _ in range(30):
        h = _proxy_alive(port)
        if h and h.get("ok"):
            return h
        time.sleep(0.15)
    raise RuntimeError(f"Local IGV proxy failed to start (see {LOCAL_PROXY_LOG})")


def _write_launchd_plist(port: int, tunnel_port: int, iris_host: str) -> None:
    LAUNCHD_PLIST.parent.mkdir(parents=True, exist_ok=True)
    LOCAL_STATE_DIR.mkdir(parents=True, exist_ok=True)
    script_abs = str(Path(__file__).resolve())
    plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>{LAUNCHD_LABEL}</string>
  <key>ProgramArguments</key><array>
    <string>{sys.executable}</string>
    <string>{script_abs}</string>
    <string>proxy</string>
    <string>--port</string><string>{port}</string>
    <string>--tunnel-port</string><string>{tunnel_port}</string>
    <string>--iris-host</string><string>{iris_host}</string>
  </array>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>{Path.home()}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>{LOCAL_PROXY_LOG}</string>
  <key>StandardErrorPath</key><string>{LOCAL_PROXY_LOG}</string>
</dict></plist>
"""
    LAUNCHD_PLIST.write_text(plist, encoding="utf-8")


def _cli() -> int:
    ap = argparse.ArgumentParser(description="Zero-touch dynamic iris tunnel & auto-wake proxy for IGV figures")
    ap.add_argument("command", choices=["up", "status", "stop", "proxy", "install", "uninstall"])
    ap.add_argument("--config", help="Remote iris IGV tracks JSON/YAML config path")
    ap.add_argument("--genome", default="mm39")
    ap.add_argument("--port", type=int, default=DEFAULT_PROXY_PORT, help="Local browser proxy port (default 8765)")
    ap.add_argument("--tunnel-port", type=int, default=DEFAULT_TUNNEL_PORT, help="Internal SSH forward port (default 18765)")
    ap.add_argument("--iris-host", default=DEFAULT_IRIS_HOST)
    ap.add_argument("--partition", default=DEFAULT_PARTITION)
    ap.add_argument("--idle-timeout", type=int, default=DEFAULT_IDLE_TIMEOUT)
    ap.add_argument("--json", action="store_true", help="Output machine-readable JSON")
    args = ap.parse_args()

    mgr = SessionManager(
        iris_host=args.iris_host,
        tunnel_port=args.tunnel_port,
        partition=args.partition,
        idle_timeout=args.idle_timeout,
    )

    if args.command == "proxy":
        LOCAL_STATE_DIR.mkdir(parents=True, exist_ok=True)
        LOCAL_PROXY_PID.write_text(str(os.getpid()), encoding="utf-8")
        srv = run_local_proxy(mgr, host="127.0.0.1", port=args.port)
        print(f"lab-igv local proxy listening on http://127.0.0.1:{args.port} (auto-wake iris via tunnel :{args.tunnel_port})", flush=True)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            srv.server_close()
        return 0

    if args.command == "up":
        _ensure_proxy_running(args.port, args.tunnel_port, args.iris_host)
        q = f"?genome={urllib.parse.quote(args.genome)}"
        if args.config:
            q += f"&config={urllib.parse.quote(args.config)}"
        t0 = time.perf_counter()
        with _NO_PROXY_OPENER.open(f"http://127.0.0.1:{args.port}/ensure{q}", timeout=60) as r:
            res = json.loads(r.read().decode("utf-8"))
        res["ready_sec"] = round(time.perf_counter() - t0, 2)
        res["proxy_url"] = f"http://127.0.0.1:{args.port}"
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            print(f"IGV bridge READY at {res['proxy_url']} -> iris node {res.get('node')} (SLURM job {res.get('job_id')}, reused={res.get('reused')}, {res['ready_sec']}s)")
        return 0

    if args.command == "status":
        h = _proxy_alive(args.port)
        out = {
            "proxy_running": bool(h),
            "proxy_url": f"http://127.0.0.1:{args.port}",
            "launchd_installed": LAUNCHD_PLIST.exists(),
            "health": h,
        }
        if args.json:
            print(json.dumps(out, indent=2))
        else:
            if not h:
                print(f"IGV bridge proxy is stopped (launchd installed: {LAUNCHD_PLIST.exists()})")
            else:
                print(f"IGV bridge proxy: {h.get('state')} at http://127.0.0.1:{args.port} (node={h.get('node')}, job={h.get('job_id')}, tracks={h.get('tracks')})")
        return 0

    if args.command == "stop":
        res = mgr.stop_remote()
        if LOCAL_PROXY_PID.exists():
            try:
                pid = int(LOCAL_PROXY_PID.read_text().strip())
                os.kill(pid, signal.SIGTERM)
            except Exception:
                pass
            LOCAL_PROXY_PID.unlink(missing_ok=True)
        print(f"IGV bridge stopped (cancelled iris job: {res.get('cancelled_job')})")
        return 0

    if args.command == "install":
        _write_launchd_plist(args.port, args.tunnel_port, args.iris_host)
        uid = os.getuid()
        subprocess.run(["launchctl", "bootout", f"gui/{uid}/{LAUNCHD_LABEL}"], capture_output=True)
        subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(LAUNCHD_PLIST)], check=True)
        _ensure_proxy_running(args.port, args.tunnel_port, args.iris_host)
        print(f"Installed launchd auto-wake IGV proxy at http://127.0.0.1:{args.port} ({LAUNCHD_PLIST})")
        return 0

    if args.command == "uninstall":
        uid = os.getuid()
        subprocess.run(["launchctl", "bootout", f"gui/{uid}/{LAUNCHD_LABEL}"], capture_output=True)
        LAUNCHD_PLIST.unlink(missing_ok=True)
        print("Uninstalled launchd IGV proxy")
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
