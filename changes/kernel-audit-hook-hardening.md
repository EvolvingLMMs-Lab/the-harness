---
core: patch
---
Close kernel audit-hook bypasses in `permissions.py` and `isolation.py`: check resolved paths for credentials, validate `os.symlink` destinations, include full `argv` for `os.exec*`/`os.spawn*`/`os.posix_spawn`, normalize Windows `\\?\` paths in `install_private_guard`, and guard UDP/DNS (`socket.sendto`/`sendmsg`/`gethostbyname`/`getnameinfo`) in `install_network_guard`.
<!-- zh -->
修复 `permissions.py` 与 `isolation.py` 中的内核审计钩子绕过漏洞：基于解析后路径检测凭证访问、校验 `os.symlink` 目标路径、为 `os.exec*`/`os.spawn*`/`os.posix_spawn` 还原完整 `argv`、在 `install_private_guard` 中规范化 Windows `\\?\` 扩展路径，并在 `install_network_guard` 中拦截未授权 UDP 与 DNS 解析调用。
