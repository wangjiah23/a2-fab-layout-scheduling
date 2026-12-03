"""Tie a Linux training or inference process to its dispatcher."""

import ctypes
import os
import signal
import sys

if __name__ == "__main__":
    parent_pid = int(sys.argv[1])
    if sys.platform == "linux":
        libc = ctypes.CDLL(None, use_errno=True)
        # PR_SET_PDEATHSIG survives exec of this same unprivileged interpreter.
        if libc.prctl(1, signal.SIGKILL, 0, 0, 0) != 0:
            err = ctypes.get_errno()
            raise OSError(err, os.strerror(err))
        if os.getppid() != parent_pid:
            sys.exit(1)
    args = sys.argv[2:]
    module = "smat_rl.infer_scene"
    if args[:1] == ["--training"]:
        module, args = "smat_rl.train", args[1:]
    os.execv(sys.executable, [sys.executable, "-m", module, *args])
