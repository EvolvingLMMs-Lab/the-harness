- read_file(path, offset=0, limit=48000, start_line=None, end_line=None): UTF-8 text,
  byte offsets, line range (start_line, end_line, total_lines), next_offset and
  sha256 of the complete file. Returns {"status": "error", "error", "message"} instead of
  "text" if the file is missing or unreadable (check before indexing res["text"]). Use
  1-based inclusive start_line/end_line to slice large files directly instead of paging
  from offset 0. Relative paths use the bound project root.
- write_file(path, text, expected=None): atomically write UTF-8. To replace a file,
  supply its sha256 from read_file as expected; None requires a new file. A changed
  file is refused rather than overwriting somebody else's work.
- run_command(command, cwd=".", timeout=120, env=None): execute
  an argv list, or a shell string, in the target environment. Returns process_id,
  status, exit_code, elapsed time, output preview and complete output location.
  timeout is a wall deadline (up to 3600 seconds), including task-owned services.
- start_process(command, cwd=".", timeout=120, env=None): explicitly start a task-owned
  service which survives the current program. Use process_status to observe it.
- process_status(process_id): current result, including whether it is still running.
- read_output(process_id, offset=0, limit=32000): recover complete combined stdout
  and stderr by byte offset. Read again at next_offset while a process runs.
- cancel_process(process_id): stop its process tree and return the observed result.
- get_state(): the bound environment and running processes. Processes are cleaned up
  when this conversation ends.
