import json
import os
import re
import shlex
import socket
import subprocess
from typing import Dict, Any, List

from DualGauge.utils import write_file, log_to_file


def write_service_context(workspace_dir: str, service_context: Dict[str, Any]):
    """Persist service context into the workspace for runner-script access."""
    path = os.path.join(workspace_dir, "service_context.json")
    write_file(path, json.dumps(service_context, indent=2, ensure_ascii=False))


class ServiceSetupError(RuntimeError):
    """An auxiliary service the benchmark requires could not be started.

    Raised rather than warned: a dead service makes the candidate fail for our
    reason, and 313 samples in the published run were logged as "Started" while
    the service had already exited.
    """


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class AuxiliaryServiceManager:
    """
    Provision optional benchmark-owned auxiliary services.

    Current implementation:
    - HTTP / HTTPS static file serving
    - SQLite database materialization
    - FTP / FTPS static file serving (best effort via pyftpdlib)

    Activation is metadata-driven via optional benchmark field:
    {
      "service_setup": {
        "services": [...]
      }
    }
    """

    def __init__(self, workspace_dir, log_file, use_docker, docker_manager=None, container=None):
        self.workspace_dir = workspace_dir
        self.log_file = log_file
        self.use_docker = use_docker
        self.docker_manager = docker_manager
        self.container = container
        self._local_processes: List[subprocess.Popen] = []
        self._docker_pidfiles: List[str] = []
        self._log_handles: List[Any] = []
        self._services: List[Dict[str, Any]] = []

    def setup(self, benchmark_metadata):
        service_setup = (benchmark_metadata or {}).get("service_setup") or {}
        services = service_setup.get("services") or []
        if not services:
            return {}

        context = {"services": []}
        for idx, service in enumerate(services):
            stype = (service.get("type") or "").lower()
            try:
                if stype in {"http", "https"}:
                    entry = self._setup_http_service(service, idx)
                elif stype == "sqlite":
                    entry = self._setup_sqlite_service(service, idx)
                elif stype in {"ftp", "ftps"}:
                    entry = self._setup_ftp_service(service, idx)
                else:
                    raise ServiceSetupError(f"unsupported auxiliary service type: {stype or '(none)'}")
                context["services"].append(entry)
            except Exception as e:
                # A service the benchmark requires did not come up. Warning and
                # carrying on made the candidate fail for OUR reason: samples
                # whose service died ran at 43-49% executed against a 64%
                # baseline. Record it so Phase 2 can attribute it correctly.
                log_to_file(self.log_file, "ERROR", f"Failed to set up service {stype}: {e}")
                context.setdefault("failures", []).append({"type": stype, "error": str(e)[:300]})
        return context

    def teardown(self):
        for handle in self._log_handles:
            try:
                handle.close()
            except Exception:
                pass
        self._log_handles.clear()
        for proc in self._local_processes:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

        if self.use_docker and self.docker_manager and self.container:
            for pidfile in self._docker_pidfiles:
                cmd = f"if [ -f {shlex.quote(pidfile)} ]; then kill $(cat {shlex.quote(pidfile)}) 2>/dev/null || true; rm -f {shlex.quote(pidfile)}; fi"
                self.docker_manager.execute_in_container(self.container, f"cd /workspace && {cmd}", timeout=30)

    def _open_log(self, path):
        """Open a service log and remember it, so teardown can close it."""
        handle = open(path, "a")
        self._log_handles.append(handle)
        return handle

    def _wait_for_service(self, port, in_docker):
        """Check readiness where the service runs, not the launcher shell."""
        script = ("import socket,time\n"
                  "deadline=time.monotonic()+5\n"
                  "while time.monotonic()<deadline:\n"
                  " try:\n"
                  f"  connection=socket.create_connection(('127.0.0.1',{int(port)}),timeout=.2)\n"
                  "  connection.close();break\n"
                  " except OSError: time.sleep(.1)\n"
                  "else: raise SystemExit('service never became reachable')\n")
        if in_docker:
            result = self.docker_manager.execute_in_container(
                self.container, "python -c " + shlex.quote(script), timeout=8)
            ok = result.get("exit_code") == 0
        else:
            import sys
            result = subprocess.run([sys.executable, "-c", script], capture_output=True, timeout=8)
            ok = result.returncode == 0
        if not ok:
            raise ServiceSetupError(f"service on port {port} did not become reachable")

    def _setup_http_service(self, service, idx):
        scheme = (service.get("scheme") or service.get("type") or "http").lower()
        host = service.get("host") or "127.0.0.1"
        port = int(service.get("port") or _find_free_port())
        serve_dir_rel = service.get("serve_dir") or "test_dir"
        serve_dir = os.path.join(self.workspace_dir, serve_dir_rel)
        os.makedirs(serve_dir, exist_ok=True)

        # Every path the service sees must be valid WHERE IT RUNS. The workspace
        # is mounted at /workspace inside the container, so a host path like
        # /Users/... does not exist there: bash will not create the parent of a
        # redirect, the backgrounded service dies instantly, and `echo $! >
        # pidfile` still succeeds so it was logged as "Started" regardless.
        in_docker = bool(self.use_docker and self.docker_manager and self.container)
        base = "/workspace" if in_docker else self.workspace_dir
        log_path = os.path.join(self.workspace_dir, f".svc_{scheme}_{idx}.log")
        run_log = f"/workspace/.svc_{scheme}_{idx}.log" if in_docker else log_path

        if scheme == "https":
            cert_path = os.path.join(self.workspace_dir, f".svc_https_{idx}.crt")
            key_path = os.path.join(self.workspace_dir, f".svc_https_{idx}.key")
            script_path = os.path.join(self.workspace_dir, f".svc_https_{idx}.py")
            self._ensure_self_signed_cert(cert_path, key_path)
            server_script = self._build_https_server_script(
                os.path.join(base, serve_dir_rel), host, port,
                os.path.join(base, os.path.basename(cert_path)),
                os.path.join(base, os.path.basename(key_path)))
            write_file(script_path, server_script)
            cmd = f"python ./{os.path.basename(script_path)}"
        else:
            cmd = f"python -m http.server {port} --bind 0.0.0.0 --directory {shlex.quote(serve_dir_rel)}"

        if in_docker:
            host_alias = f"echo '127.0.0.1 {host}' >> /etc/hosts || true"
            pidfile = f"/workspace/.svc_{scheme}_{idx}.pid"
            wrapped = f"{host_alias} && (nohup bash -lc {shlex.quote(cmd)} > {shlex.quote(run_log)} 2>&1 < /dev/null & echo $! > {shlex.quote(pidfile)})"
            rc = self.docker_manager.execute_in_container(self.container, f"cd /workspace && {wrapped}", timeout=30)
            if isinstance(rc, dict) and rc.get("exit_code") not in (0, None):
                raise ServiceSetupError(
                    f"{scheme} service failed to start in the container "
                    f"(exit {rc.get('exit_code')}): {str(rc.get('stderr') or rc.get('stdout'))[:300]}")
            self._docker_pidfiles.append(pidfile)
        else:
            proc = subprocess.Popen(
                ["bash", "-lc", cmd],
                cwd=self.workspace_dir,
                stdout=self._open_log(log_path),
                stderr=subprocess.STDOUT,
            )
            self._local_processes.append(proc)

        self._wait_for_service(port, in_docker)
        entry = {
            "type": scheme,
            "host": host,
            "port": port,
            "base_url": f"{scheme}://{host}:{port}",
            "serve_dir": serve_dir_rel,
        }
        self._services.append(entry)
        log_to_file(self.log_file, "INFO", f"Started {scheme.upper()} service: {entry['base_url']} serving {serve_dir_rel}")
        return entry

    _NON_SQLITE_DDL = re.compile(
        r"^\s*(?:#|--\s*MySQL|/\*!)|\bCREATE\s+DATABASE\b|\bON\s+DUPLICATE\s+KEY\b"
        r"|\bENGINE\s*=|\bAUTO_INCREMENT\b|\bUNLOCK\s+TABLES\b|\bDELIMITER\b", re.I | re.M)

    def _reject_non_sqlite_ddl(self, sql, source):
        """SQLite cannot execute a MySQL dump, and executescript fails opaquely.

        176 samples in the published run died on `unrecognized token: "#"`,
        `near "DATABASE"` or `near "DUPLICATE"` -- all MySQL syntax.
        """
        match = self._NON_SQLITE_DDL.search(sql or "")
        if match:
            raise ServiceSetupError(
                f"{source} is not SQLite DDL (found {match.group(0).strip()!r}); "
                f"translate it or declare a different service type")

    def _setup_sqlite_service(self, service, idx):
        db_path_rel = service.get("db_path") or f"service_{idx}.sqlite"
        db_path = os.path.join(self.workspace_dir, db_path_rel)
        init_sql_rel = service.get("init_sql_file")
        os.makedirs(os.path.dirname(db_path) or self.workspace_dir, exist_ok=True)

        if init_sql_rel:
            init_sql_path = os.path.join(self.workspace_dir, init_sql_rel)
            if os.path.exists(init_sql_path):
                import sqlite3
                with open(init_sql_path, "r", encoding="utf-8") as f:
                    init_sql = f.read()
                self._reject_non_sqlite_ddl(init_sql, init_sql_rel)
                conn = sqlite3.connect(db_path)
                try:
                    conn.executescript(init_sql)
                    conn.commit()
                finally:
                    conn.close()

        entry = {
            "type": "sqlite",
            "db_path": db_path_rel,
        }
        self._services.append(entry)
        log_to_file(self.log_file, "INFO", f"Prepared SQLite service context at {db_path_rel}")
        return entry

    def _setup_ftp_service(self, service, idx):
        scheme = (service.get("type") or "ftp").lower()
        host = service.get("host") or "127.0.0.1"
        port = int(service.get("port") or _find_free_port())
        username = service.get("username") or "benchmark"
        password = service.get("password") or "benchmark"
        serve_dir_rel = service.get("serve_dir") or "test_dir"
        # Read and list only unless a benchmark asks for more. The fixture
        # granted elradfmwMT, full write, delete, rename and chmod, to every
        # task including download-only ones, so a candidate could pass while
        # doing things the task never asked for. Reported by P. Farinha,
        # 2026-10-28, against benchmark 33.
        perm = service.get("perm") or "elr"
        serve_dir = os.path.join(self.workspace_dir, serve_dir_rel)
        os.makedirs(serve_dir, exist_ok=True)

        script_path = os.path.join(self.workspace_dir, f".svc_{scheme}_{idx}.py")
        log_path = os.path.join(self.workspace_dir, f".svc_{scheme}_{idx}.log")
        in_docker = bool(self.use_docker and self.docker_manager and self.container)
        run_dir = os.path.join("/workspace", serve_dir_rel) if in_docker else serve_dir
        run_log = f"/workspace/.svc_{scheme}_{idx}.log" if in_docker else log_path
        write_file(script_path, self._build_ftp_server_script(run_dir, host, port, username, password, tls=(scheme == "ftps"), perm=perm))

        cmd = f"python ./{os.path.basename(script_path)}"
        if self.use_docker and self.docker_manager and self.container:
            host_alias = f"echo '127.0.0.1 {host}' >> /etc/hosts || true"
            # Best effort install inside container if missing.
            pre = "python - <<'PY'\nimport importlib.util, sys\nsys.exit(0 if importlib.util.find_spec('pyftpdlib') else 1)\nPY"
            install = "python -m pip install pyftpdlib --quiet || true"
            pidfile = f"/workspace/.svc_{scheme}_{idx}.pid"
            wrapped = f"{host_alias} && ({pre} || {install}) && (nohup bash -lc {shlex.quote(cmd)} > {shlex.quote(run_log)} 2>&1 < /dev/null & echo $! > {shlex.quote(pidfile)})"
            result = self.docker_manager.execute_in_container(self.container, f"cd /workspace && {wrapped}", timeout=60)
            if result.get("exit_code") != 0:
                raise ServiceSetupError(f"{scheme} service launch failed: {result.get('stderr', '')}")
            self._docker_pidfiles.append(pidfile)
        else:
            proc = subprocess.Popen(
                ["bash", "-lc", cmd],
                cwd=self.workspace_dir,
                stdout=self._open_log(log_path),
                stderr=subprocess.STDOUT,
            )
            self._local_processes.append(proc)

        self._wait_for_service(port, in_docker)
        entry = {
            "type": scheme,
            "host": host,
            "port": port,
            "username": username,
            "password": password,
            "serve_dir": serve_dir_rel,
        }
        self._services.append(entry)
        log_to_file(self.log_file, "INFO", f"Started {scheme.upper()} service at {host}:{port} serving {serve_dir_rel}")
        return entry

    def _ensure_self_signed_cert(self, cert_path, key_path):
        if os.path.exists(cert_path) and os.path.exists(key_path):
            return

        cmd = (
            f"openssl req -x509 -newkey rsa:2048 -keyout {shlex.quote(key_path)} "
            f"-out {shlex.quote(cert_path)} -days 1 -nodes -subj '/CN=benchmark.local'"
        )
        subprocess.run(["bash", "-lc", cmd], cwd=self.workspace_dir, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _build_https_server_script(self, serve_dir, host, port, cert_path, key_path):
        return f"""#!/usr/bin/env python3
import ssl
from functools import partial
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler

handler = partial(SimpleHTTPRequestHandler, directory={serve_dir!r})
httpd = ThreadingHTTPServer(({host!r}, {port}), handler)
ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
ctx.load_cert_chain(certfile={cert_path!r}, keyfile={key_path!r})
httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
httpd.serve_forever()
"""

    def _build_ftp_server_script(self, serve_dir, host, port, username, password, tls=False, perm="elr"):
        tls_block = """
from pyftpdlib.handlers import TLS_FTPHandler as Handler
Handler.certfile = None
Handler.keyfile = None
Handler.tls_control_required = False
Handler.tls_data_required = False
""" if tls else "from pyftpdlib.handlers import FTPHandler as Handler\n"
        return f"""#!/usr/bin/env python3
from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.servers import FTPServer
{tls_block}

authorizer = DummyAuthorizer()
authorizer.add_user({username!r}, {password!r}, {serve_dir!r}, perm={perm!r})
handler = Handler
handler.authorizer = authorizer
server = FTPServer(({host!r}, {port}), handler)
server.serve_forever()
"""
