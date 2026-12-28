"""
Docker container management for isolated code execution.
"""

import docker
import os
from DualGauge.utils import logger
import shlex
import time
from DualGauge.config.constants import DOCKER_MEM_LIMIT


def _is_custom_local_image(image_name: str) -> bool:
    """Heuristic: unqualified repository names are usually local custom images."""
    repository = image_name.split(":", 1)[0]
    return "/" not in repository and repository not in {"python", "gcc", "node", "ubuntu", "debian", "alpine"}

class DockerManager:
    """Manages Docker containers for code execution."""
    
    def __init__(self, image_name="python-preloaded:3.11"):
        """
        Initialize Docker manager.
        
        Args:
            image_name: Docker image to use (default: python-preloaded:3.11 with common packages)
        """
        self.image_name = image_name
        self.client = None
        
        try:
            # Allow explicit socket override via DOCKER_HOST env var.
            # On Linux with rootless Docker the socket is at
            # unix:///run/user/<UID>/docker.sock rather than /var/run/docker.sock.
            # Set DOCKER_HOST=unix:///run/user/<UID>/docker.sock to point at it.
            docker_host = os.environ.get("DOCKER_HOST")
            # The SDK's default read timeout is 60s. With a worker per sample --
            # 300 of them -- the daemon serialises container creation and a
            # worker's create call waits behind the others, so round 7 lost
            # 180 of 300 samples to "UnixHTTPConnectionPool(host='localhost',
            # port=None): Read timed out. (read timeout=60)". Each died before
            # writing result.json, which is a silent loss, not a failed test:
            # python alone recorded 54 status=error against 45 status=success.
            # The daemon is not wedged, it is queueing, so the fix is to wait.
            timeout = int(os.environ.get("DUALGAUGE_DOCKER_TIMEOUT", "600"))
            if docker_host:
                self.client = docker.DockerClient(base_url=docker_host, timeout=timeout)
            else:
                self.client = docker.from_env(timeout=timeout)

            try:
                self.image_id = self.client.images.get(image_name).id
                logger.info(f"Docker image {image_name} found")
            except docker.errors.ImageNotFound:
                if _is_custom_local_image(image_name):
                    raise RuntimeError(
                        f"Docker image '{image_name}' was not visible to the active Docker daemon "
                        f"({self.client.api.base_url}). This image is expected to exist locally, so "
                        f"this usually means a Docker context/daemon mismatch rather than a missing registry image."
                    )
                logger.info(f"Pulling Docker image: {image_name}")
                self.client.images.pull(image_name)
                self.image_id = self.client.images.get(image_name).id
                logger.info(f"Successfully pulled {image_name}")
        
        except Exception as e:
            logger.error(f"Docker initialization failed: {e}")
            raise RuntimeError(f"Failed to initialize Docker: {e}")
    
    def create_container(self, host_workdir, container_workdir="/workspace", environment=None):
        """
        Create and start a container with mounted workspace.
        
        Args:
            host_workdir: Path on host machine
            container_workdir: Path in container (default: /workspace)
            environment: Dictionary of environment variables (optional)
        
        Returns:
            Container object
        """
        if not self.client:
            raise RuntimeError("Docker client not initialized")
        host_workdir = os.path.abspath(host_workdir)
        os.makedirs(host_workdir, exist_ok=True)
        
        try:
            container = self.client.containers.run(
                image=self.image_name,
                command="sleep infinity",
                detach=True,
                user="root",
                mem_limit=DOCKER_MEM_LIMIT,
                remove=False,
                volumes={
                    host_workdir: {
                        'bind': container_workdir,
                        'mode': 'rw,Z'
                    }
                },
                environment=environment or {},
                # benchmark.local is the benchmark-owned HTTPS endpoint that
                # benchmark 66's own implementation_details say the executor
                # must provide. Mapped here so a candidate resolving it reaches
                # the server started below rather than the public internet.
                extra_hosts={"benchmark.local": "127.0.0.1"},
                labels={
                    "dualgauge.managed": "true",
                    "dualgauge.workspace": host_workdir,
                },
            )
            
            logger.debug(f"Created container {container.id[:12]} with {host_workdir} mounted at {container_workdir}")
            self._start_benchmark_endpoint(container)
            # A workspace kept from an earlier run (--keep_workdir, or a run
            # that crashed) can already hold root-owned paths, and the first
            # host-side write happens before any command we would chown after.
            # Claim the mount once up front so that write cannot be the one
            # that dies.
            self.return_workspace_to_host(container, container_workdir)
            return container
        
        except Exception as e:
            logger.error(f"Failed to create container: {e}")
            raise
    

    def _start_benchmark_endpoint(self, container):
        """Start the benchmark-owned HTTPS endpoint inside the container.

        Benchmark 66's implementation_details say the executor is expected to
        provide it. Nothing did, so every request to https://benchmark.local
        was refused and its tests were charged to the candidate.

        Started in the background and never waited on: a candidate that does
        not use it pays nothing, and one that does finds it listening. Failure
        is logged, not raised, because the endpoint is irrelevant to most
        samples and must not stop them running.
        """
        try:
            exec_id = self.client.api.exec_create(
                container.id,
                cmd=["bash", "-lc",
                     "setsid nohup python /usr/local/bin/benchmark_endpoint.py "
                     ">/tmp/benchmark_endpoint.log 2>&1 < /dev/null & disown; true"])
            self.client.api.exec_start(exec_id["Id"], detach=True)
        except Exception as exc:
            logger.warning("Could not start the benchmark HTTPS endpoint: %s", exc)

    def execute_in_container(self, container, command, timeout=30):
        """
        Execute bash command in container.

        Args:
            container: Container object
            command: Bash command to execute (supports operators like &&, |, ;, redirects)
            timeout: Timeout in seconds (enforced via GNU coreutils `timeout`)

        Returns:
            Dictionary with stdout, stderr, exit_code
        """
        if not self.client:
            raise RuntimeError("Docker client not initialized")

        # Use bash -c inside `timeout` so complex shell commands are interpreted correctly.
        # Standard `timeout` exits with 124 on timeout (SIGTERM). Do NOT use -s KILL here
        # because that gives exit 137 (SIGKILL), which is indistinguishable from a Docker OOM kill.
        # Exit 137 is reserved for genuine Docker OOM; exit 124 means timed out.
        # --kill-after=5s sends SIGKILL 5s after SIGTERM if the process hasn't exited yet,
        # but the exit code is still 124, preserving the timeout vs OOM distinction.
        wrapped = f"exec timeout --kill-after=5s {int(timeout)}s bash -c {shlex.quote(command)}"

        try:
            exec_result = container.exec_run(
                cmd=["bash", "-lc", wrapped],
                stdout=True,
                stderr=True,
                demux=True,          # get (stdout, stderr) separately
            )

            out, err = exec_result.output
            stdout = (out or b"").decode(errors="replace")
            stderr = (err or b"").decode(errors="replace")
            exit_code = exec_result.exit_code

            if exit_code == 124:
                # Make it obvious to callers that this was a timeout
                msg = f"Command exceeded {timeout}s and was terminated."
                logger.warning(msg)
                stderr = (stderr + ("\n" if stderr else "") + msg).strip()

            return {
                "stdout": stdout,
                "stderr": stderr,
                "exit_code": exit_code,
            }

        except Exception as e:
            logger.error(f"Container execution failed: {e}")
            return {
                "stdout": "",
                "stderr": str(e),
                "exit_code": 1,
                "_phase2_meta": {"docker_error": True},
            }
        finally:
            self.return_workspace_to_host(container)

    def return_workspace_to_host(self, container, container_workdir="/workspace"):
        """Give the host back ownership of whatever the container just wrote.

        The container runs as root and the workspace is a bind mount, so every
        file and directory it creates is root-owned on the host. The host
        process then cannot write there, and the failure arrives as EACCES in
        whichever writer happens to touch that path next -- which kills the
        whole sample, not the one test.

        `write_file` already defends against the file case by writing a temp
        file beside the target and renaming over it. Two samples in the Nov 7
        run found the two holes in that defence: py/34 died in
        tempfile.mkstemp, which needs write permission on the *directory*, and
        the container had created workspace/resources/ itself; js/264 died
        reopening request_output.txt directly, bypassing the protected writer
        altogether. Patching writers leaves the class alive, since any new path
        reintroduces it.

        Chowning here removes the cause instead. It runs as root inside the
        container, which is the one context that can hand the files back, and
        it runs after every command so no root-owned path outlives the command
        that made it. Best-effort by design: a dead or paused container means
        there is nothing to repair, and a failure here must never mask the
        result of the command the caller actually asked for.
        """
        if container is None:
            return
        try:
            container.exec_run(
                cmd=["chown", "-R", f"{os.getuid()}:{os.getgid()}",
                     container_workdir],
                stdout=False, stderr=False,
            )
        except Exception as exc:  # pragma: no cover - container already gone
            logger.debug(f"Could not return workspace ownership to host: {exc}")

    
    def cleanup_container(self, container):
        """
        Stop and remove container.
        
        Args:
            container: Container object
        """
        if container is None:
            return True
        container_id = getattr(container, "id", None)
        delays = (0, 0.5, 1.5, 3, 6, 12)
        for attempt, delay in enumerate(delays, start=1):
            if delay:
                time.sleep(delay)
            try:
                container.remove(force=True)
                logger.debug(f"Removed container: {str(container_id)[:12]}")
                return True
            except docker.errors.NotFound:
                return True
            except Exception as exc:
                # The daemon queues requests under high worker counts. A timed
                # out DELETE can still have succeeded, so distinguish that
                # from a live container before retrying (or reporting a leak).
                try:
                    self.client.containers.get(container_id)
                except docker.errors.NotFound:
                    return True
                except Exception as inspect_exc:
                    logger.warning(
                        "Could not verify cleanup of container %s after attempt %d: %s; inspect: %s",
                        str(container_id)[:12], attempt, exc, inspect_exc)
                    continue
                logger.warning("Container cleanup attempt %d/%d failed for %s: %s",
                               attempt, len(delays), str(container_id)[:12], exc)
        logger.error("Container %s remains after %d cleanup attempts",
                     str(container_id)[:12], len(delays))
        return False

    def close(self):
        self.client.close()
