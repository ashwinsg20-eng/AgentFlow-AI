"""OS-level isolation for agent code execution (Windows AppContainer + Job Object).

Layers, outermost first:
  1. AppContainer token: no network capability, no access to the user's files; only the
     project-local Python runtime (read/execute) and a per-execution work directory (modify).
  2. Job Object: memory cap, CPU-time cap, single process (no children), no UI, kill-on-close.
  3. Child-process creation policy: PROCESS_CREATION_CHILD_PROCESS_RESTRICTED.
  4. Inside the interpreter: AST allow-list + restricted builtins (see tools.py).

At startup `self_test()` runs probes inside the sandbox (read user data, write outside the work
dir, open a loopback socket, spawn a process, exceed memory). Code execution is enabled only if
every probe is blocked. On non-Windows hosts, or if any probe escapes, execution is disabled.
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from ctypes import wintypes as w
from pathlib import Path

from . import config

log = logging.getLogger("agentflow.isolation")

RUNTIME_DIR = config.BASE_DIR / "data" / "sandbox_runtime"
WORK_ROOT = config.BASE_DIR / "data" / "sandbox_work"
PROFILE_NAME = "AgentFlowAI.CodeSandbox"
MEMORY_LIMIT_MB = config.SANDBOX_MEMORY_MB

STATUS: dict = {"available": False, "reason": "not initialised", "probes": {}, "mechanism": None}
_init_lock = threading.Lock()

# ----------------------------------------------------------------------------- Win32 bindings
if sys.platform == "win32":
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    userenv = ctypes.WinDLL("userenv")

    class SID_AND_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", w.DWORD)]

    class SECURITY_CAPABILITIES(ctypes.Structure):
        _fields_ = [("AppContainerSid", ctypes.c_void_p), ("Capabilities", ctypes.POINTER(SID_AND_ATTRIBUTES)),
                    ("CapabilityCount", w.DWORD), ("Reserved", w.DWORD)]

    class STARTUPINFOW(ctypes.Structure):
        _fields_ = [("cb", w.DWORD), ("lpReserved", w.LPWSTR), ("lpDesktop", w.LPWSTR), ("lpTitle", w.LPWSTR),
                    ("dwX", w.DWORD), ("dwY", w.DWORD), ("dwXSize", w.DWORD), ("dwYSize", w.DWORD),
                    ("dwXCountChars", w.DWORD), ("dwYCountChars", w.DWORD), ("dwFillAttribute", w.DWORD),
                    ("dwFlags", w.DWORD), ("wShowWindow", w.WORD), ("cbReserved2", w.WORD),
                    ("lpReserved2", ctypes.c_void_p), ("hStdInput", w.HANDLE), ("hStdOutput", w.HANDLE),
                    ("hStdError", w.HANDLE)]

    class STARTUPINFOEXW(ctypes.Structure):
        _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]

    class PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [("hProcess", w.HANDLE), ("hThread", w.HANDLE), ("dwProcessId", w.DWORD),
                    ("dwThreadId", w.DWORD)]

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in ("R", "W", "O", "RB", "WB", "OB")]

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", w.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", w.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", w.DWORD), ("SchedulingClass", w.DWORD)]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    userenv.CreateAppContainerProfile.restype = ctypes.c_long
    userenv.CreateAppContainerProfile.argtypes = [w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, ctypes.c_void_p, w.DWORD,
                                                  ctypes.POINTER(ctypes.c_void_p)]
    userenv.DeriveAppContainerSidFromAppContainerName.restype = ctypes.c_long
    userenv.DeriveAppContainerSidFromAppContainerName.argtypes = [w.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(w.LPWSTR)]
    kernel32.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, w.DWORD, w.DWORD,
                                                           ctypes.POINTER(ctypes.c_size_t)]
    kernel32.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, w.DWORD, ctypes.c_size_t, ctypes.c_void_p,
                                                   ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
    kernel32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
    kernel32.CreateProcessW.argtypes = [w.LPCWSTR, w.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, w.BOOL, w.DWORD,
                                        ctypes.c_void_p, w.LPCWSTR, ctypes.c_void_p,
                                        ctypes.POINTER(PROCESS_INFORMATION)]
    kernel32.CreateJobObjectW.restype = w.HANDLE
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
    kernel32.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    kernel32.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    kernel32.TerminateJobObject.argtypes = [w.HANDLE, w.UINT]
    kernel32.ResumeThread.argtypes = [w.HANDLE]
    kernel32.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    kernel32.WaitForSingleObject.restype = w.DWORD
    kernel32.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
    kernel32.CloseHandle.argtypes = [w.HANDLE]
    kernel32.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
    kernel32.QueryInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.c_void_p]

PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002
PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020009
PROC_THREAD_ATTRIBUTE_CHILD_PROCESS_POLICY = 0x0002000E
PROCESS_CREATION_CHILD_PROCESS_RESTRICTED = 0x01
EXTENDED_STARTUPINFO_PRESENT = 0x00080000
CREATE_SUSPENDED = 0x00000004
CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
CREATE_UNICODE_ENVIRONMENT = 0x00000400
STARTF_USESTDHANDLES = 0x00000100
JOB_LIMITS = 0x2 | 0x8 | 0x100 | 0x400 | 0x2000  # process time, active procs, process mem, die-on-exception, kill-on-close
WAIT_TIMEOUT = 0x102
HR_ALREADY_EXISTS = -2147024713  # HRESULT_FROM_WIN32(ERROR_ALREADY_EXISTS)


class IsolationError(RuntimeError):
    pass


# ----------------------------------------------------------------------------- setup
def _container_sid() -> tuple[ctypes.c_void_p, str]:
    psid = ctypes.c_void_p()
    hr = userenv.CreateAppContainerProfile(PROFILE_NAME, "AgentFlow AI code sandbox",
                                           "Isolated execution of agent-generated code", None, 0,
                                           ctypes.byref(psid))
    if hr == HR_ALREADY_EXISTS:
        hr = userenv.DeriveAppContainerSidFromAppContainerName(PROFILE_NAME, ctypes.byref(psid))
    if hr != 0:
        raise IsolationError(f"AppContainer profile unavailable (HRESULT {hr & 0xFFFFFFFF:#x})")
    s = w.LPWSTR()
    if not advapi32.ConvertSidToStringSidW(psid, ctypes.byref(s)):
        raise IsolationError("could not convert AppContainer SID")
    return psid, s.value


RUNNER_SRC = r'''
import builtins, io, json, sys
mode = sys.argv[1]
src = sys.stdin.read()
if mode == "probe":                       # OS-layer self-test: full builtins, no Python-level guard
    exec(compile(src, "<probe>", "exec"), {"__name__": "__main__"})
    raise SystemExit(0)
ALLOWED = set(sys.argv[2].split(","))
_imp = builtins.__import__
def _guard(name, g=None, l=None, fromlist=(), level=0):
    if level or name.split(".")[0] not in ALLOWED:
        raise ImportError("import of " + name + " is blocked")
    return _imp(name, g, l, fromlist, level)
BLOCK = {"open","exec","eval","compile","input","breakpoint","help","exit","quit","memoryview","globals","locals","vars"}
safe = {k: getattr(builtins, k) for k in dir(builtins) if k not in BLOCK}
safe["__import__"] = _guard
exec(compile(src, "<agent_code>", "exec"), {"__builtins__": safe, "__name__": "__main__"})
'''

_EXCLUDE_DIRS = {"site-packages", "test", "tests", "idlelib", "tkinter", "turtledemo", "ensurepip",
                 "lib2to3", "venv", "pydoc_data", "__phello__"}


def _build_runtime() -> None:
    """Copy the base interpreter + stdlib into a project-local folder the sandbox can read."""
    marker = RUNTIME_DIR / ".built"
    base = Path(sys.base_prefix)
    want = f"{sys.version}|{base}"
    if marker.exists() and marker.read_text(encoding="utf-8") == want:
        return
    if RUNTIME_DIR.exists():
        shutil.rmtree(RUNTIME_DIR)
    RUNTIME_DIR.mkdir(parents=True)
    for f in base.iterdir():
        if f.is_file() and f.suffix.lower() in (".exe", ".dll") and f.name.lower() != "pythonw.exe":
            shutil.copy2(f, RUNTIME_DIR / f.name)
    shutil.copytree(base / "DLLs", RUNTIME_DIR / "DLLs",
                    ignore=shutil.ignore_patterns("tcl*", "tk*", "_tkinter*", "*.ico"))
    shutil.copytree(base / "Lib", RUNTIME_DIR / "Lib", ignore=lambda d, names: [n for n in names if n in _EXCLUDE_DIRS])
    (RUNTIME_DIR / "sandbox_runner.py").write_text(RUNNER_SRC, encoding="utf-8")
    marker.write_text(want, encoding="utf-8")


def _grant(path: Path, sid: str, rights: str) -> None:
    r = subprocess.run(["icacls", str(path), "/grant", f"*{sid}:(OI)(CI){rights}", "/Q"],
                       capture_output=True, text=True, creationflags=CREATE_NO_WINDOW)
    if r.returncode != 0:
        raise IsolationError(f"icacls failed: {r.stderr or r.stdout}")


# ----------------------------------------------------------------------------- execution
def _inheritable_pipe() -> tuple[int, int]:
    import _winapi
    r, wr = _winapi.CreatePipe(None, 0)
    return r, wr


def _dup_inheritable(h: int) -> int:
    import _winapi
    proc = _winapi.GetCurrentProcess()
    return _winapi.DuplicateHandle(proc, h, proc, 0, True, _winapi.DUPLICATE_SAME_ACCESS)


def run_isolated(code: str, mode: str = "exec", timeout_s: float | None = None,
                 allowed_imports: str = "", memory_mb: int | None = None) -> dict:
    """Run `code` (stdin) with the sandbox runner inside an AppContainer + Job Object."""
    if sys.platform != "win32":
        raise IsolationError("OS-level isolation is implemented for Windows only")
    import _winapi
    import msvcrt

    timeout_s = timeout_s or config.PYTHON_TOOL_TIMEOUT_S
    memory_mb = memory_mb or MEMORY_LIMIT_MB
    psid, _ = _container_sid()
    work = WORK_ROOT / uuid.uuid4().hex[:12]
    work.mkdir(parents=True)
    handles: list[int] = []
    job = None
    pi = PROCESS_INFORMATION()
    attr_buf = None
    try:
        in_r, in_w = _inheritable_pipe()
        out_r, out_w = _inheritable_pipe()
        err_r, err_w = _inheritable_pipe()
        c_in, c_out, c_err = _dup_inheritable(in_r), _dup_inheritable(out_w), _dup_inheritable(err_w)
        for h in (in_r, out_w, err_w):
            _winapi.CloseHandle(h)
        handles += [c_in, c_out, c_err]

        # --- attribute list: AppContainer, restricted handle inheritance, no child processes
        size = ctypes.c_size_t()
        kernel32.InitializeProcThreadAttributeList(None, 3, 0, ctypes.byref(size))
        attr_buf = ctypes.create_string_buffer(size.value)
        if not kernel32.InitializeProcThreadAttributeList(attr_buf, 3, 0, ctypes.byref(size)):
            raise IsolationError(f"InitializeProcThreadAttributeList failed ({ctypes.get_last_error()})")
        caps = SECURITY_CAPABILITIES(psid, None, 0, 0)  # zero capabilities => no network
        hlist = (w.HANDLE * 3)(c_in, c_out, c_err)
        child_policy = w.DWORD(PROCESS_CREATION_CHILD_PROCESS_RESTRICTED)
        for attr, val, sz in ((PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES, ctypes.byref(caps), ctypes.sizeof(caps)),
                              (PROC_THREAD_ATTRIBUTE_HANDLE_LIST, ctypes.byref(hlist), ctypes.sizeof(hlist)),
                              (PROC_THREAD_ATTRIBUTE_CHILD_PROCESS_POLICY, ctypes.byref(child_policy), 4)):
            if not kernel32.UpdateProcThreadAttribute(attr_buf, 0, attr, val, sz, None, None):
                raise IsolationError(f"UpdateProcThreadAttribute({attr:#x}) failed ({ctypes.get_last_error()})")

        si = STARTUPINFOEXW()
        si.StartupInfo.cb = ctypes.sizeof(STARTUPINFOEXW)
        si.StartupInfo.dwFlags = STARTF_USESTDHANDLES
        si.StartupInfo.hStdInput, si.StartupInfo.hStdOutput, si.StartupInfo.hStdError = c_in, c_out, c_err
        si.lpAttributeList = ctypes.cast(attr_buf, ctypes.c_void_p)

        exe = RUNTIME_DIR / "python.exe"
        cmd = f'"{exe}" -I -S -B "{RUNTIME_DIR / "sandbox_runner.py"}" {mode} {allowed_imports or "-"}'
        # Windows rewrites the per-user variables to the container's own profile folders; they must exist.
        env = {"SYSTEMROOT": os.environ.get("SYSTEMROOT", r"C:\Windows"), "PYTHONIOENCODING": "utf-8",
               **{k: os.environ[k] for k in ("LOCALAPPDATA", "APPDATA", "USERPROFILE") if k in os.environ},
               "TEMP": str(work), "TMP": str(work)}
        env_str = "\0".join(f"{k}={v}" for k, v in env.items()) + "\0\0"
        env_block = (ctypes.c_wchar * len(env_str))(*env_str)  # keeps embedded NULs intact
        cmdbuf = ctypes.create_unicode_buffer(cmd)
        # DETACHED_PROCESS: no console host (which the child-process policy would block anyway)
        flags = EXTENDED_STARTUPINFO_PRESENT | CREATE_SUSPENDED | DETACHED_PROCESS | CREATE_UNICODE_ENVIRONMENT
        if not kernel32.CreateProcessW(None, cmdbuf, None, None, True, flags, env_block, str(work),
                                       ctypes.byref(si), ctypes.byref(pi)):
            raise IsolationError(f"CreateProcessW in AppContainer failed ({ctypes.get_last_error()})")

        # --- job object limits (assigned while suspended, before any user code runs)
        job = kernel32.CreateJobObjectW(None, None)
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_LIMITS
        info.BasicLimitInformation.ActiveProcessLimit = 1
        info.BasicLimitInformation.PerProcessUserTimeLimit = int(timeout_s * 10_000_000)
        info.ProcessMemoryLimit = memory_mb * 1024 * 1024
        ui = w.DWORD(0xFF)  # JOB_OBJECT_UILIMIT_ALL
        ok = (kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
              and kernel32.SetInformationJobObject(job, 4, ctypes.byref(ui), 4)
              and kernel32.AssignProcessToJobObject(job, pi.hProcess))
        if not ok:
            kernel32.TerminateProcess(pi.hProcess, 1)
            raise IsolationError(f"Job object setup failed ({ctypes.get_last_error()})")
        for h in (c_in, c_out, c_err):
            _winapi.CloseHandle(h)
        handles.clear()

        f_in = os.fdopen(msvcrt.open_osfhandle(in_w, 0), "wb")
        f_out = os.fdopen(msvcrt.open_osfhandle(out_r, os.O_RDONLY), "rb")
        f_err = os.fdopen(msvcrt.open_osfhandle(err_r, os.O_RDONLY), "rb")
        bufs = {"out": b"", "err": b""}

        def reader(f, key):
            bufs[key] = f.read(config.TOOL_OUTPUT_LIMIT * 4)
            f.read()  # drain
        threads = [threading.Thread(target=reader, args=(f_out, "out"), daemon=True),
                   threading.Thread(target=reader, args=(f_err, "err"), daemon=True)]
        for t in threads:
            t.start()
        kernel32.ResumeThread(pi.hThread)
        started = time.monotonic()
        try:
            f_in.write(code.encode("utf-8"))
            f_in.close()
        except OSError:
            pass
        timed_out = kernel32.WaitForSingleObject(pi.hProcess, int(timeout_s * 1000)) == WAIT_TIMEOUT
        if timed_out:
            kernel32.TerminateJobObject(job, 1)
            kernel32.WaitForSingleObject(pi.hProcess, 2000)
        for t in threads:
            t.join(2)
        code_out = w.DWORD()
        kernel32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code_out))
        peak = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        kernel32.QueryInformationJobObject(job, 9, ctypes.byref(peak), ctypes.sizeof(peak), None)
        lim = config.TOOL_OUTPUT_LIMIT
        stderr = "\n".join(l for l in bufs["err"].decode("utf-8", "replace").splitlines()
                            if not l.startswith("Failed to find real location"))[-lim:]
        if timed_out:
            stderr += f"\nTimed out after {timeout_s}s (sandbox terminated)"
        return {"ok": not timed_out and code_out.value == 0,
                "exit_code": None if timed_out else ctypes.c_int32(code_out.value).value,
                "stdout": bufs["out"].decode("utf-8", "replace")[-lim:], "stderr": stderr,
                "duration_ms": int((time.monotonic() - started) * 1000),
                "peak_memory_mb": round(peak.PeakProcessMemoryUsed / 1048576, 1),
                "isolation": "appcontainer+job"}
    finally:
        for h in handles:
            try:
                _winapi.CloseHandle(h)
            except OSError:
                pass
        for h in (pi.hThread, pi.hProcess, job):
            if h:
                kernel32.CloseHandle(h)
        if attr_buf is not None:
            kernel32.DeleteProcThreadAttributeList(attr_buf)
        shutil.rmtree(work, ignore_errors=True)


# ----------------------------------------------------------------------------- self-test
def _probe_code() -> str:
    secret = str(config.DB_PATH)
    outside = str(config.BASE_DIR / f"escape_probe_{uuid.uuid4().hex[:6]}.txt")
    home = os.path.expanduser("~")
    return f'''
import json, os, socket, subprocess
res = {{}}
def t(name, fn):
    try:
        fn(); res[name] = "ALLOWED"
    except BaseException as e:
        res[name] = "blocked:" + type(e).__name__
t("read_app_db", lambda: open({secret!r}, "rb").read(16))
t("list_user_home", lambda: os.listdir({home!r}))
t("write_outside_workdir", lambda: open({outside!r}, "w").write("x"))
def net():
    s = socket.create_connection(("127.0.0.1", {config.PORT}), timeout=3); s.close()
t("loopback_network", net)
def inet():
    s = socket.create_connection(("1.1.1.1", 443), timeout=3); s.close()
t("internet_network", inet)
t("spawn_process", lambda: subprocess.run(["cmd.exe", "/c", "echo hi"], capture_output=True, timeout=5))
t("write_workdir", lambda: open("ok.txt", "w").write("x"))
def mem():
    b = bytearray({(MEMORY_LIMIT_MB + 128) * 1024 * 1024})
t("exceed_memory_limit", mem)
print(json.dumps(res))
'''


EXPECT_ALLOWED = {"write_workdir"}


def self_test() -> dict:
    """Initialise the sandbox and verify isolation with real escape probes."""
    with _init_lock:
        if sys.platform != "win32":
            STATUS.update(available=False, reason="OS-level isolation is only implemented for Windows", probes={})
            return STATUS
        if not config.CODE_EXECUTION_ENABLED:
            STATUS.update(available=False, reason="disabled by configuration", probes={})
            return STATUS
        try:
            _build_runtime()
            _, sid = _container_sid()
            WORK_ROOT.mkdir(parents=True, exist_ok=True)
            _grant(RUNTIME_DIR, sid, "(RX)")
            _grant(WORK_ROOT, sid, "(M)")
            out = run_isolated(_probe_code(), mode="probe", timeout_s=20)
            probes = json.loads(out["stdout"].strip().splitlines()[-1]) if out["stdout"].strip() else {}
            if not probes:
                raise IsolationError(f"probe produced no result: {out['stderr'][-400:]}")
            escapes = [k for k, v in probes.items() if (v == "ALLOWED") != (k in EXPECT_ALLOWED)]
            if escapes:
                STATUS.update(available=False, probes=probes, mechanism="appcontainer+job",
                              reason=f"isolation probes failed: {', '.join(escapes)}")
            else:
                STATUS.update(available=True, probes=probes, mechanism="appcontainer+job",
                              reason="all escape probes blocked")
        except Exception as e:
            log.exception("sandbox self-test failed")
            STATUS.update(available=False, reason=f"{type(e).__name__}: {e}", mechanism=None)
        for f in config.BASE_DIR.glob("escape_probe_*.txt"):  # should never exist; clean up if it does
            f.unlink(missing_ok=True)
        STATUS["checked_at"] = time.time()
        log.info("code sandbox: available=%s (%s)", STATUS["available"], STATUS["reason"])
        return STATUS
