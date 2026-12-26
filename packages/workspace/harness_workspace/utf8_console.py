"""Windows: execute a command whose console has the code page of UTF-8 (`worker.Process`): python utf8_console.py PROGRAM ARGUMENT...

PowerShell, cmd and the programs of Windows write what goes to a pipe in the code page of their console. That of a new console is the one
of the language of the system, which has no character for much of what they are given. A process inherits the console of the one that
starts it, so it is set here, before the command, and nothing of the command itself is changed.

Standard library only."""
import ctypes
import subprocess
import sys

if __name__ == "__main__":
    kernel32 = ctypes.windll.kernel32
    kernel32.SetConsoleOutputCP(65001)
    kernel32.SetConsoleCP(65001)
    try:
        code = subprocess.Popen(sys.argv[1:]).wait()
    except OSError as error:
        sys.stderr.buffer.write((str(error) + "\n").encode("utf-8"))
        sys.stderr.flush()
        code = 1
    kernel32.ExitProcess(ctypes.c_uint(code & 0xFFFFFFFF))
