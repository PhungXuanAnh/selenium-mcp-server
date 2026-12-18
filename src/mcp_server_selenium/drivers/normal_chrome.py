import json
import logging
import os
import platform
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from datetime import datetime
from typing import Optional

from selenium import webdriver
from selenium.common.exceptions import NoSuchWindowException, WebDriverException
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.webdriver.chrome.service import Service as ChromeService

from .. import desktop_tray
from ..config import DISABLE_LOCAL_NETWORK_ACCESS_CHECKS
from ..focus_guard import FocusGuard, FocusGuardedChrome

logger = logging.getLogger(__name__)


def _local_network_access_arguments() -> list[str]:
    if not DISABLE_LOCAL_NETWORK_ACCESS_CHECKS:
        return []
    return ["--disable-features=LocalNetworkAccessChecks"]


class NormalChromeDriver:
    """Normal Chrome WebDriver implementation."""
    
    def __init__(self, user_data_dir: str = "", profile: str = "Default"):
        self.user_data_dir = user_data_dir
        self.debug_port = 0
        self.profile = profile
        self.driver: Optional[webdriver.Chrome] = None
        self.focus_guard = FocusGuard(lambda: self.user_data_dir)
    
    @staticmethod
    def _get_chromedriver_path(browser_version: Optional[str]) -> Optional[str]:
        """Return a chromedriver for the running Chrome, downloading to ~/.cache/selenium if needed.

        Chrome keeps running its old version after the installed binary is updated, and
        chromedriver refuses a browser of another major version, so the running version decides.
        Uses the same cache location as selenium manager, bypassing its network-first lookup.
        """
        # Detect OS/arch -> Chrome for Testing platform string
        _machine = platform.machine().lower()
        _platform_map = {
            ("linux",  "x86_64"):  "linux64",
            ("linux",  "aarch64"): "linux-arm64",
            ("darwin", "x86_64"):  "mac-x64",
            ("darwin", "arm64"):   "mac-arm64",
            ("win32",  "amd64"):   "win64",
            ("win32",  "x86_64"):  "win64",
        }
        _plat = _platform_map.get((sys.platform, _machine))
        if not _plat:
            logger.warning(f"Unsupported platform ({sys.platform}/{_machine}); falling back to selenium manager")
            return None
        _exe = "chromedriver.exe" if sys.platform == "win32" else "chromedriver"

        if not browser_version:
            logger.warning("Could not read the running Chrome version; falling back to selenium manager")
            return None

        # Cache path: ~/.cache/selenium/chromedriver/{platform}/{version}/{exe}
        # This is the same path selenium manager uses on all OSes
        _platform_cache = os.path.join(
            os.path.expanduser("~"), ".cache", "selenium", "chromedriver", _plat
        )
        _cached = NormalChromeDriver._cached_chromedriver(_platform_cache, browser_version, _exe)
        if _cached:
            logger.debug(f"Using cached chromedriver {_cached} for Chrome {browser_version}")
            return _cached

        # Not cached — download it ourselves. Chrome for Testing publishes only some patch
        # releases (e.g. 159.0.8154.59 but not stable 159.0.8154.58), so take the build's latest.
        _driver_version = browser_version
        try:
            _driver_version = NormalChromeDriver._latest_chromedriver_patch(browser_version)
            return NormalChromeDriver._download_chromedriver(
                _platform_cache, _driver_version, _plat, _exe
            )
        except Exception as dl_err:
            _url = NormalChromeDriver._chromedriver_url(_driver_version, _plat)
            _cache_dir = os.path.join(_platform_cache, _driver_version)
            _cache_path = os.path.join(_cache_dir, _exe)
            _manual_cmd = (
                f"python -c \""
                f"import urllib.request,zipfile,os,shutil,tempfile; "
                f"t=tempfile.mkdtemp(); z=os.path.join(t,'cd.zip'); "
                f"urllib.request.urlretrieve('{_url}',z); "
                f"zf=zipfile.ZipFile(z); "
                f"m=[n for n in zf.namelist() if n.endswith('{_exe}')][0]; "
                f"zf.extract(m,t); "
                f"os.makedirs(r'{_cache_dir}',exist_ok=True); "
                f"shutil.copy(os.path.join(t,m),r'{_cache_path}'); "
                f"os.chmod(r'{_cache_path}',0o755); "
                f"print('Done')\""
            )
            _err = f"Auto-download failed: {dl_err}. Download manually:\n  {_manual_cmd}"
            logger.error(_err)
            print(_err, flush=True)
            return None

    @staticmethod
    def _cached_chromedriver(platform_cache: str, browser_version: str, exe: str) -> Optional[str]:
        """Return the newest cached chromedriver with the browser's major version, if any."""
        major = browser_version.split(".")[0]
        try:
            versions = os.listdir(platform_cache)
        except OSError:
            return None
        candidates = []
        for version in versions:
            path = os.path.join(platform_cache, version, exe)
            if version.split(".")[0] == major and os.path.isfile(path):
                candidates.append((tuple(int(part) for part in version.split(".")), path))
        if not candidates:
            return None
        return max(candidates)[1]

    @staticmethod
    def _latest_chromedriver_patch(browser_version: str) -> str:
        """Return the newest Chrome for Testing release of the browser's build."""
        build = browser_version.rsplit(".", 1)[0]
        url = (
            "https://googlechromelabs.github.io/chrome-for-testing/"
            "latest-patch-versions-per-build.json"
        )
        with urllib.request.urlopen(url, timeout=10) as resp:
            builds = json.loads(resp.read())["builds"]
        if build not in builds:
            raise LookupError(f"Chrome for Testing has no chromedriver for build {build}")
        return builds[build]["version"]

    @staticmethod
    def _chromedriver_url(version: str, plat: str) -> str:
        return (
            f"https://storage.googleapis.com/chrome-for-testing-public/"
            f"{version}/{plat}/chromedriver-{plat}.zip"
        )

    @staticmethod
    def _download_chromedriver(platform_cache: str, version: str, plat: str, exe: str) -> str:
        """Download one chromedriver release into the cache and return its path."""
        _url = NormalChromeDriver._chromedriver_url(version, plat)
        _cache_dir = os.path.join(platform_cache, version)
        _cache_path = os.path.join(_cache_dir, exe)

        _msg = f"chromedriver {version} not in cache. Downloading from {_url} ..."
        logger.warning(_msg)
        print(_msg, flush=True)

        os.makedirs(_cache_dir, exist_ok=True)
        _zip_path = os.path.join(tempfile.mkdtemp(), "chromedriver.zip")
        _last_pct = [-1]

        def _progress(block_count, block_size, total_size):
            if total_size > 0:
                pct = min(100, block_count * block_size * 100 // total_size)
                rounded = (pct // 10) * 10
                if rounded > _last_pct[0]:
                    _last_pct[0] = rounded
                    _p = f"Downloading chromedriver {version}: {rounded}%"
                    logger.info(_p)
                    print(_p, flush=True)

        urllib.request.urlretrieve(_url, _zip_path, reporthook=_progress)

        with zipfile.ZipFile(_zip_path, "r") as zf:
            _members = [n for n in zf.namelist() if n.endswith(f"/{exe}") or n == exe]
            if not _members:
                raise FileNotFoundError(f"{exe} not found in zip")
            _tmp_dir = os.path.dirname(_zip_path)
            zf.extract(_members[0], _tmp_dir)
            shutil.copy(os.path.join(_tmp_dir, _members[0]), _cache_path)

        os.chmod(_cache_path, 0o755)

        # Remove old versions from cache (keep only the one we just downloaded)
        if os.path.isdir(platform_cache):
            for _old in os.listdir(platform_cache):
                _old_path = os.path.join(platform_cache, _old)
                if os.path.isdir(_old_path) and _old != version:
                    shutil.rmtree(_old_path, ignore_errors=True)
                    logger.info(f"Removed old chromedriver cache: {_old_path}")

        _done = f"chromedriver {version} saved to {_cache_path}"
        logger.info(_done)
        print(_done, flush=True)
        return _cache_path

    def _running_browser_version(self) -> Optional[str]:
        """Return the version of the Chrome on the debug port, e.g. 158.0.8127.107."""
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{self.debug_port}/json/version", timeout=2
            ) as resp:
                browser = json.loads(resp.read()).get("Browser", "")
        except (OSError, ValueError):
            return None
        match = re.search(r"(\d+\.\d+\.\d+\.\d+)", browser)
        if not match:
            return None
        return match.group(1)

    def _port_file_path(self) -> Optional[str]:
        """Path to a file that records the debug port for this user_data_dir."""
        if self.user_data_dir:
            return os.path.join(self.user_data_dir, ".selenium_debug_port")
        return None

    def _is_chrome_on_port(self, port: int, check_user_data_dir: bool = False) -> bool:
        """Verify a port belongs to Chrome, optionally with matching user_data_dir.

        1. Hits http://127.0.0.1:{port}/json/version to confirm Chrome DevTools.
        2. If check_user_data_dir is True, inspects process command line to
           confirm --user-data-dir matches self.user_data_dir.
        """
        # Step 1: Confirm it's Chrome via DevTools Protocol
        try:
            req = urllib.request.Request(f"http://127.0.0.1:{port}/json/version")
            with urllib.request.urlopen(req, timeout=2) as resp:
                data = json.loads(resp.read())
            browser = data.get("Browser", "")
            if "Chrome" not in browser and "Chromium" not in browser:
                logger.debug(f"Port {port} is not Chrome (Browser={browser!r})")
                return False
        except Exception:
            return False

        # Step 2: Verify user_data_dir via process command line
        if not check_user_data_dir or not self.user_data_dir:
            return True

        port_flag = f"--remote-debugging-port={port}"
        dir_flag = f"--user-data-dir={self.user_data_dir}"
        try:
            if sys.platform == "linux":
                port_owner_visible = False
                for entry in os.listdir("/proc"):
                    if not entry.isdigit():
                        continue
                    try:
                        with open(f"/proc/{entry}/cmdline", "rb") as f:
                            cmdline = f.read().decode("utf-8", errors="replace")
                        if port_flag not in cmdline:
                            continue
                        port_owner_visible = True
                        if dir_flag in cmdline:
                            return True
                    except (PermissionError, FileNotFoundError, ProcessLookupError):
                        continue
                # Inside a PID-namespace sandbox (e.g. bwrap --unshare-pid) the Chrome
                # owning the port is invisible; trust the DevTools check then.
                if not port_owner_visible:
                    return True
            else:
                # macOS / Windows: use ps or trust the DevTools check
                result = subprocess.run(
                    ["ps", "aux"], capture_output=True, text=True, timeout=3
                )
                for line in result.stdout.splitlines():
                    if port_flag in line and dir_flag in line:
                        return True
        except Exception:
            return True  # If process inspection fails, trust the DevTools check

        logger.debug(f"Chrome on port {port} does not use user_data_dir={self.user_data_dir}")
        return False

    def _find_chrome_port_by_user_data_dir(self) -> Optional[int]:
        """Find the debug port of a running Chrome that uses self.user_data_dir.

        Scans process command lines for --user-data-dir=<our dir> and extracts
        --remote-debugging-port=<N>.  Returns the port if found and DevTools
        responds on it, otherwise None.
        """
        if not self.user_data_dir:
            return None

        dir_flag = f"--user-data-dir={self.user_data_dir}"
        port_re = re.compile(r"--remote-debugging-port=(\d+)")

        candidates: list[int] = []
        try:
            if sys.platform == "linux":
                for entry in os.listdir("/proc"):
                    if not entry.isdigit():
                        continue
                    try:
                        with open(f"/proc/{entry}/cmdline", "rb") as f:
                            cmdline = f.read().decode("utf-8", errors="replace")
                        if dir_flag not in cmdline:
                            continue
                        m = port_re.search(cmdline)
                        if m:
                            candidates.append(int(m.group(1)))
                    except (PermissionError, FileNotFoundError, ProcessLookupError):
                        continue
            else:
                result = subprocess.run(
                    ["ps", "aux"], capture_output=True, text=True, timeout=3
                )
                for line in result.stdout.splitlines():
                    if dir_flag in line:
                        m = port_re.search(line)
                        if m:
                            candidates.append(int(m.group(1)))
        except Exception:
            return None

        # Verify each candidate via DevTools Protocol
        for port in candidates:
            if self._is_chrome_on_port(port, check_user_data_dir=True):
                logger.info(
                    f"Discovered running Chrome on port {port} for {self.user_data_dir}"
                )
                return port
        return None

    def _kill_chrome_with_user_data_dir(self) -> bool:
        """Kill Chrome processes using self.user_data_dir (e.g. started without debug port).

        This is needed when Chrome is running with our user_data_dir but was not
        started with --remote-debugging-port, so we cannot connect to it and
        cannot start a new instance (Chrome locks the user data dir).
        Sends SIGTERM first, then SIGKILL after 5 s if still alive.
        Returns True if at least one process was killed.
        """
        if not self.user_data_dir:
            return False

        dir_flag = f"--user-data-dir={self.user_data_dir}"
        pids: list[int] = []

        try:
            if sys.platform == "linux":
                for entry in os.listdir("/proc"):
                    if not entry.isdigit():
                        continue
                    try:
                        with open(f"/proc/{entry}/cmdline", "rb") as f:
                            cmdline = f.read().decode("utf-8", errors="replace")
                        if dir_flag in cmdline and ("chrome" in cmdline.lower() or "chromium" in cmdline.lower()):
                            pids.append(int(entry))
                    except (PermissionError, FileNotFoundError, ProcessLookupError):
                        continue
            else:
                result = subprocess.run(
                    ["ps", "aux"], capture_output=True, text=True, timeout=3
                )
                for line in result.stdout.splitlines():
                    if dir_flag in line and ("chrome" in line.lower() or "chromium" in line.lower()):
                        parts = line.split()
                        if len(parts) > 1 and parts[1].isdigit():
                            pids.append(int(parts[1]))
        except Exception:
            return False

        if not pids:
            return False

        logger.warning(
            f"Found Chrome process(es) {pids} using {self.user_data_dir} without "
            f"a debug port we can connect to. Killing to free the user data dir."
        )

        for pid in pids:
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                continue
            except PermissionError:
                logger.error(f"No permission to kill PID {pid}")
                continue

        # Wait up to 5 s for graceful shutdown, then SIGKILL stragglers
        for _ in range(10):
            time.sleep(0.5)
            alive = []
            for pid in pids:
                try:
                    os.kill(pid, 0)  # Check if still alive
                    alive.append(pid)
                except ProcessLookupError:
                    pass
            if not alive:
                break
            pids = alive
        else:
            for pid in pids:
                try:
                    os.kill(pid, signal.SIGKILL)
                    logger.warning(f"Sent SIGKILL to PID {pid}")
                except (ProcessLookupError, PermissionError):
                    pass
            time.sleep(1)

        logger.info("Killed Chrome process(es) that were blocking the user data dir")
        return True

    def _read_saved_port(self) -> Optional[int]:
        """Read a previously saved debug port and verify it's Chrome with our user_data_dir."""
        pf = self._port_file_path()
        if pf and os.path.isfile(pf):
            try:
                with open(pf) as f:
                    port = int(f.read().strip())
                if self._is_chrome_on_port(port, check_user_data_dir=True):
                    return port
            except (ValueError, OSError):
                pass
        return None

    def _save_port(self) -> None:
        """Save the current debug port to the user_data_dir."""
        pf = self._port_file_path()
        if pf:
            try:
                os.makedirs(os.path.dirname(pf), exist_ok=True)
                with open(pf, "w") as f:
                    f.write(str(self.debug_port))
            except OSError:
                pass

    def check_chrome_debugger_port(self) -> bool:
        """Check if Chrome is running with remote debugging port open.

        Verifies via Chrome DevTools Protocol endpoint, not just TCP.
        """
        return self._is_chrome_on_port(self.debug_port)

    def _wait_for_debug_port(self, timeout: float = 20.0, interval: float = 0.5) -> bool:
        """Poll the DevTools port until it responds or timeout elapses."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.check_chrome_debugger_port():
                return True
            time.sleep(interval)
        return False

    def _detect_linux_display(self) -> Optional[str]:
        """Detect an active X display by scanning /tmp/.X11-unix sockets."""
        try:
            sockets = sorted(os.listdir("/tmp/.X11-unix"))
        except OSError:
            return None
        for name in sockets:
            if name.startswith("X") and name[1:].isdigit():
                return f":{name[1:]}"
        return None

    def _chrome_env(self) -> dict:
        """Build env for the Chrome subprocess.

        When the MCP server is spawned by a parent (e.g. codex CLI) that does
        not forward $DISPLAY / $XAUTHORITY, Chrome fails to start with
        "Missing X server or $DISPLAY". Auto-detect the active X display and
        a usable Xauthority so Chrome can attach to the user's GUI session.
        """
        env = os.environ.copy()
        if sys.platform == "linux" and not env.get("DISPLAY"):
            detected = self._detect_linux_display() or ":0"
            env["DISPLAY"] = detected
            logger.info(f"DISPLAY not set in environment — defaulting to {detected} for Chrome")
        if sys.platform == "linux" and not env.get("XAUTHORITY"):
            home = env.get("HOME") or os.path.expanduser("~")
            uid = os.getuid()
            candidates = [
                os.path.join(home, ".Xauthority"),
                f"/run/user/{uid}/gdm/Xauthority",
                f"/run/user/{uid}/.mutter-Xwaylandauth.*",
            ]
            # Expand the glob entry
            import glob as _glob
            expanded: list[str] = []
            for c in candidates:
                if any(ch in c for ch in "*?["):
                    expanded.extend(_glob.glob(c))
                else:
                    expanded.append(c)
            for candidate in expanded:
                if os.path.isfile(candidate) and os.access(candidate, os.R_OK):
                    env["XAUTHORITY"] = candidate
                    logger.info(f"XAUTHORITY not set — using {candidate} for Chrome")
                    break
            else:
                logger.warning(
                    "XAUTHORITY not set and no readable Xauthority file found. "
                    "Chrome may fail to connect to the X server. "
                    "Pass DISPLAY/XAUTHORITY explicitly via the MCP server env."
                )
        return env

    def _with_close_to_tray(self, cmd: list[str]) -> tuple[list[str], dict]:
        """Make the window close hide Chrome to the tray; Chrome still starts without it."""
        env = self._chrome_env()
        if not sys.platform.startswith("linux"):
            return cmd, env
        from mcp_server_selenium.server import get_workspace_root
        try:
            env = desktop_tray.prepare_chrome_env(
                env, self.user_data_dir, self.profile, get_workspace_root()
            )
        except desktop_tray.TrayUnavailable as error:
            logger.warning(f"Chrome close-to-tray is disabled: {error}")
            return cmd, env
        return cmd + desktop_tray.CHROME_ARGUMENTS, env

    def _start_tray_daemon(self) -> None:
        if not sys.platform.startswith("linux"):
            return
        try:
            desktop_tray.start_daemon(self._chrome_env(), self.user_data_dir)
        except desktop_tray.TrayUnavailable as error:
            logger.warning(f"Selenium MCP tray icon is disabled: {error}")

    def _open_chrome_stderr_log(self):
        """Open a temp file to capture Chrome stderr for diagnostics on failure."""
        try:
            return tempfile.NamedTemporaryFile(
                prefix="selenium-mcp-chrome-", suffix=".log", delete=False
            )
        except Exception:
            return subprocess.DEVNULL

    def _log_chrome_failure(self, process, stderr_log) -> None:
        """Log diagnostic info when Chrome fails to expose the debug port."""
        log_path = getattr(stderr_log, "name", None)
        try:
            if hasattr(stderr_log, "close"):
                stderr_log.close()
        except Exception:
            pass

        exit_code = None
        try:
            exit_code = process.poll()
        except Exception:
            pass

        tail = ""
        if log_path and os.path.isfile(log_path):
            try:
                with open(log_path, "rb") as f:
                    data = f.read()[-4000:]
                tail = data.decode("utf-8", errors="replace").strip()
            except Exception:
                pass

        logger.error(
            "Failed to start Chrome or confirm debugging port %s is open "
            "(pid=%s, exit_code=%s, stderr_log=%s)%s",
            self.debug_port,
            getattr(process, "pid", "?"),
            exit_code,
            log_path,
            f"\nChrome stderr tail:\n{tail}" if tail else "",
        )

    def _ensure_page_target_exists(self) -> None:
        """Ensure Chrome has at least one `page` target so chromedriver can attach.

        ChromeDriver fails with 'unable to discover open pages' if all open
        targets are extension service workers / background pages. This happens
        when the user closes all browser tabs but Chrome itself is still
        running (e.g. only a DevTools window remains). Create an about:blank
        page via the DevTools HTTP endpoint (preferred — bypasses --remote-allow-origins) with a WebSocket
        fallback for newer Chrome versions that disable /json/new.
        """
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{self.debug_port}/json", timeout=2
            ) as resp:
                targets = json.loads(resp.read())
        except Exception as e:
            logger.debug(f"Could not list DevTools targets on port {self.debug_port}: {e}")
            return

        if any(t.get("type") == "page" for t in targets):
            return

        logger.warning(
            f"No `page` targets on port {self.debug_port} "
            f"({len(targets)} non-page targets). Creating about:blank tab "
            f"so chromedriver can attach."
        )

        # Method 1: legacy PUT /json/new (works without --remote-allow-origins)
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{self.debug_port}/json/new?about:blank",
                method="PUT",
            )
            with urllib.request.urlopen(req, timeout=3) as resp:
                if resp.status == 200:
                    logger.info("Created about:blank page via /json/new")
                    return
        except Exception as e:
            logger.debug(f"/json/new failed ({e}); trying WebSocket fallback")

        # Method 2: Target.createTarget over the browser-level WebSocket.
        # Requires Chrome to have been started with --remote-allow-origins=*
        # (or matching origin), which we now do for chrome instances we launch.
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{self.debug_port}/json/version", timeout=2
            ) as resp:
                version_info = json.loads(resp.read())
            ws_url = version_info.get("webSocketDebuggerUrl")
            if not ws_url:
                logger.error("Browser webSocketDebuggerUrl missing from /json/version")
                return

            try:
                from websocket import create_connection  # websocket-client
            except ImportError:
                logger.error(
                    "websocket-client not installed; cannot create page target. "
                    "Manually open a tab in Chrome and retry."
                )
                return

            ws = create_connection(
                ws_url,
                timeout=5,
                origin=f"http://127.0.0.1:{self.debug_port}",
            )
            try:
                ws.send(json.dumps({
                    "id": 1,
                    "method": "Target.createTarget",
                    "params": {"url": "about:blank"},
                }))
                resp_msg = ws.recv()
                logger.debug(f"Target.createTarget response: {resp_msg}")
            finally:
                ws.close()

            # Give Chrome a moment to register the new target
            for _ in range(20):
                time.sleep(0.1)
                try:
                    with urllib.request.urlopen(
                        f"http://127.0.0.1:{self.debug_port}/json", timeout=2
                    ) as resp:
                        targets = json.loads(resp.read())
                    if any(t.get("type") == "page" for t in targets):
                        logger.info("Created about:blank page target via WebSocket")
                        return
                except Exception:
                    continue
            logger.warning(
                "Could not create a page target. If Chrome was started without "
                "--remote-allow-origins=* and /json/new is disabled, please open "
                "a tab manually in Chrome and retry."
            )
        except Exception as e:
            logger.error(f"Failed to create page target: {e}")

    def start_chrome(self, custom_user_data_dir: str = "") -> bool:
        """Start Chrome with remote debugging enabled on specified port"""
        try:
            if custom_user_data_dir:
                self.user_data_dir = custom_user_data_dir
            elif not self.user_data_dir:
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                self.user_data_dir = f"/tmp/chrome-debug-{timestamp}"
            
            logger.info(f"Starting Chrome with debugging port {self.debug_port} and user data dir {self.user_data_dir}")
            
            # Start Chrome as a subprocess
            cmd = [
                "google-chrome-stable",
                f"--remote-debugging-port={self.debug_port}",
                f"--user-data-dir={self.user_data_dir}",
                f"--profile-directory={self.profile}",
                "--remote-allow-origins=*",  # Allow our DevTools WS reconnects
                "--no-first-run",
                "--no-default-browser-check",
                "--start-maximized",  # Start Chrome maximized
                *_local_network_access_arguments(),
            ]
            
            cmd, env = self._with_close_to_tray(cmd)
            stderr_log = self._open_chrome_stderr_log()
            process = subprocess.Popen(
                cmd, 
                stdout=subprocess.DEVNULL, 
                stderr=stderr_log,
                start_new_session=True,  # Detach from the parent process
                env=env,
            )
            
            # Poll for the DevTools port — Chrome may take several seconds to
            # bind (cold start, slow disk, etc.)
            if self._wait_for_debug_port(timeout=20.0):
                logger.info(f"Chrome started successfully on port {self.debug_port}")
                self._save_port()
                return True
            self._log_chrome_failure(process, stderr_log)
            return False
        except Exception as e:
            logger.error(f"Error starting Chrome: {str(e)}")
            return False

    def initialize_driver(self, custom_user_data_dir: str = "") -> webdriver.Chrome:
        """Initialize and return a WebDriver instance based on browser choice"""
        # A freshly launched Chrome window is mapped with desktop focus.
        with self.focus_guard.protect():
            return self._initialize_driver(custom_user_data_dir)

    def _initialize_driver(self, custom_user_data_dir: str = "") -> webdriver.Chrome:
        
        # Set user_data_dir if provided
        if custom_user_data_dir:
            self.user_data_dir = custom_user_data_dir
        
        # Auto-detect port: saved file -> process scan -> allocate new
        saved = self._read_saved_port()
        if saved:
            self.debug_port = saved
            logger.info(f"Found existing Chrome on port {saved} for {self.user_data_dir}")
        else:
            # Port file missing/stale — scan running processes for Chrome
            # with our user_data_dir (handles port file out-of-sync)
            discovered = self._find_chrome_port_by_user_data_dir()
            if discovered:
                self.debug_port = discovered
                self._save_port()  # Update the stale port file
            else:
                # No Chrome with debug port found — kill any non-debug Chrome
                # that locks our user_data_dir before starting a fresh one
                self._kill_chrome_with_user_data_dir()
                from mcp_server_selenium.server import find_available_port
                self.debug_port = find_available_port()
                logger.info(f"Auto-detected available port: {self.debug_port}")
        
        # Check if Chrome is already running with remote debugging
        if not self.check_chrome_debugger_port():
            logger.info(f"Chrome not detected on port {self.debug_port}, attempting to start a new instance")
            
            if not self.user_data_dir:
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                self.user_data_dir = f"/tmp/chrome-debug-{timestamp}"
            
            logger.info(f"Starting Chrome with debugging port {self.debug_port} and user data dir {self.user_data_dir}")
            
            # Start Chrome as a subprocess
            cmd = [
                "google-chrome-stable",
                f"--remote-debugging-port={self.debug_port}",
                f"--user-data-dir={self.user_data_dir}",
                f"--profile-directory={self.profile}",
                "--remote-allow-origins=*",  # Allow our DevTools WS reconnects
                "--no-first-run",
                "--no-default-browser-check",
                "--enable-logging",  # Enable logging
                "--start-maximized",  # Start Chrome maximized
                *_local_network_access_arguments(),
            ]
            
            cmd, env = self._with_close_to_tray(cmd)
            stderr_log = self._open_chrome_stderr_log()
            process = subprocess.Popen(
                cmd, 
                stdout=subprocess.DEVNULL, 
                stderr=stderr_log,
                start_new_session=True,  # Detach from the parent process
                env=env,
            )
            
            # Poll for the DevTools port — Chrome may take several seconds to
            # bind (cold start, slow disk, etc.)
            if not self._wait_for_debug_port(timeout=20.0):
                self._log_chrome_failure(process, stderr_log)
                raise RuntimeError("Failed to start Chrome browser")
            self._save_port()
        else:
            logger.info(f"Chrome already running with remote debugging port {self.debug_port}")
        self._start_tray_daemon()

        # Ensure at least one normal page exists; otherwise chromedriver fails
        # with "unable to discover open pages" (e.g. when only extension
        # service workers / DevTools windows are open).
        self._ensure_page_target_exists()

        # Setup capabilities to enable browser logging
        options = ChromeOptions()
        options.debugger_address = f"127.0.0.1:{self.debug_port}"
        
        # Set logging preferences for both browser logs and performance logs
        options.set_capability('goog:loggingPrefs', {
            'browser': 'ALL',
            'performance': 'ALL'
        })
        
        # Resolve chromedriver from cache (downloading if needed) to bypass selenium manager
        _driver_path = self._get_chromedriver_path(self._running_browser_version())
        service = ChromeService(executable_path=_driver_path) if _driver_path else ChromeService()
        
        # Create the driver
        self.driver = FocusGuardedChrome(service=service, options=options)
        self.driver.focus_guard = self.focus_guard
        
        # Maximize the window
        try:
            self.driver.maximize_window()
        except Exception:
            pass  # Already maximized or window state not changeable
        
        # Set longer page load timeout
        self.driver.set_page_load_timeout(120)
        self.driver.set_script_timeout(120)
        
        return self.driver

    def _recover_window_handle(self) -> None:
        """Switch to a valid window if the current one was closed by the user.

        Handles the 'no such window: target window already closed' error that
        occurs when a user manually closes or changes tabs in Chrome while the
        MCP server is running.
        """
        try:
            # This will raise NoSuchWindowException if the current tab is gone.
            # Catch broad Exception because a dead chromedriver raises raw
            # urllib3/http.client errors (RemoteDisconnected, ConnectionRefused,
            # MaxRetryError) that are NOT subclasses of WebDriverException.
            _ = self.driver.title
        except Exception:
            try:
                handles = self.driver.window_handles
                if handles:
                    self.driver.switch_to.window(handles[-1])
                    logger.info(
                        f"Recovered from stale window — switched to window "
                        f"{handles[-1]!r} ({len(handles)} open)"
                    )
                else:
                    # All tabs closed but Chrome is still running — open a blank tab
                    self.driver.execute_script("window.open('about:blank');")
                    self.driver.switch_to.window(self.driver.window_handles[-1])
                    logger.info("All tabs were closed — opened a new blank tab")
            except Exception as e:
                # Session is completely dead — force reinitialize
                logger.warning(f"Window recovery failed ({e}), reinitializing driver")
                try:
                    self.driver.quit()
                except Exception:
                    pass
                self.driver = None
                self.driver = self.initialize_driver(custom_user_data_dir=self.user_data_dir)

    def ensure_driver_initialized(self) -> webdriver.Chrome:
        """Ensure that the WebDriver is initialized.
        
        This function checks if the WebDriver instance is initialized.
        If not, it initializes a new WebDriver instance.
        
        Returns:
            The initialized WebDriver instance.
            
        Raises:
            RuntimeError: If the WebDriver fails to initialize.
        """
        if self.driver is None:
            logger.info("WebDriver is not initialized, initializing now...")
            try:
                self.driver = self.initialize_driver(custom_user_data_dir=self.user_data_dir)
                logger.info("WebDriver initialized successfully")
            except Exception as e:
                logger.error(f"Failed to initialize WebDriver: {str(e)}")
                raise RuntimeError(f"Failed to initialize WebDriver: {str(e)}")
        else:
            # Driver exists — verify current window is still valid.
            # User may have closed the tab manually in Chrome.
            self._recover_window_handle()
        return self.driver
    
    def quit(self):
        """Quit the WebDriver instance."""
        if self.driver is not None:
            logger.info("Disconnecting from Chrome instance (but leaving browser open)")
            self.driver.quit()
            self.driver = None
