---
title: "桌面应用"
description: "在 Windows、macOS 或 Linux 上安装并打开 The Harness 桌面应用，让它开机继续运行，以及如何卸载。"
---

桌面应用把 The Harness 需要的一切装在一个安装包里：自带的 Python 运行时、Harness 本身，以及带托盘图标的窗口。你不需要装 Python。开发者照旧用 `pip install the-harness`（见[安装](/docs/zh-cn/getting-started/install/)）。窗口里有什么、有哪些按键，见[应用](/docs/zh-cn/use/app/)。

从[最新发布](https://github.com/EvolvingLMMs-Lab/the-harness/releases/latest)下载对应系统的安装包：

| 系统 | 文件 |
|---|---|
| Windows | `The.Harness_X.Y.Z_x64-setup.exe`（或 `.msi`） |
| macOS（Apple 芯片） | `The.Harness_X.Y.Z_aarch64.dmg` |
| Linux | `The.Harness_X.Y.Z_amd64.AppImage` 或 `The.Harness_X.Y.Z_amd64.deb` |

macOS（Apple 芯片）也可以用 Homebrew 安装：

```bash
brew tap EvolvingLMMs-Lab/tap
brew trust --cask EvolvingLMMs-Lab/tap/the-harness   # Homebrew 7+
brew install --cask EvolvingLMMs-Lab/tap/the-harness
```

## 安装与第一次打开

**Windows。** Windows 安装包暂未做代码签名，第一次运行时 Microsoft Defender SmartScreen 会显示"Windows 已保护你的电脑"，发布者为未知。点 **更多信息**，确认文件是 `The.Harness_…_x64-setup.exe`，再点 **仍要运行**。

**macOS。** `.dmg` 和应用已完成 Apple Developer ID 代码签名与公证。打开 `.dmg`，把 **The Harness** 拖进 **应用程序** 并打开（macOS 首次询问是否打开从互联网下载的应用时，点 **打开**）。第一次启动注册登录项时，macOS 还会提示"已添加后台项目"，那就是下面说的登录项。

**Linux。** AppImage 要先加上可执行权限（`chmod +x The.Harness_*.AppImage`），并需要 FUSE 2（Ubuntu 上是 `libfuse2`）。`.deb` 用 `sudo apt install ./The.Harness_X.Y.Z_amd64.deb` 安装，并带上 `the-harness` 命令。

## 开机后继续运行

安装包默认打开"登录时启动"，和 Ollama 一样，所以重启电脑后你的 agent 会自己接着运行。登录项用的是系统自己的机制：

| 系统 | 登录项 |
|---|---|
| Windows | 计划任务"The Harness host"；不允许建计划任务时，改为"启动"文件夹里的启动项 |
| macOS | LaunchAgent，`~/Library/LaunchAgents/com.lmms-lab.harness.host.plist` |
| Linux | systemd 用户服务 `harness-host.service` |

用 `HARNESS_DATA` 或 `HARNESS_HOME` 换了目录时，登录项是单独的一个，名字后面带这一套目录的短代码（`The Harness host 0a1b2c3d4e5f`、`com.lmms-lab.harness.host.0a1b2c3d4e5f.plist`、`harness-host-0a1b2c3d4e5f.service`）。下面的命令和设置项只管自己这一套目录的登录项。

托盘菜单的 **开机时启动** 和设置项 `agent.autostart` 显示这个登录项是否存在，并可以开关它。在终端里：

```bash
the-harness host install     # 登录时启动
the-harness host status      # 系统里现在是否会启动
the-harness host uninstall   # 不再登录时启动
```

如果你在系统自己的设置里删掉了这个登录项，The Harness 里也显示为关。

在 Linux 服务器上，用户服务要在没有人登录时也运行，需要打开 linger；没打开时 `the-harness host install` 会提示：

```bash
sudo loginctl enable-linger "$USER"
```

## `the-harness` 命令

应用自带给终端用的 `the-harness` 命令。它用应用自己的 Python 运行，所以终端里用的和应用是同一个版本，并且跟着应用一起更新。

| 系统 | 在哪里 |
|---|---|
| Windows | 安装目录下的 `runtime\bin\harness.exe`。安装包把这个文件夹加进 PATH（`.exe` 安装包加进当前用户的，`.msi` 加进整台电脑的），卸载时移除 |
| macOS | 在菜单栏菜单里选 **在 PATH 中安装“harness”命令**。它把 `/usr/local/bin/harness` 链接到应用；这个文件夹需要管理员权限时，macOS 会要求输入管理员密码。**从 PATH 中卸载“harness”命令** 删掉这个链接 |
| Linux | `.deb` 安装 `/usr/bin/harness`；AppImage 没有命令 |

装好后新开一个终端，确认一下：

```bash
the-harness --version
```

如果 PATH 里已经有另一个 `harness`（用 `pip` 或 `uv` 装的），终端会继续用那一个。它和应用共用同一份数据，但不会跟着应用更新，而两个版本共用一份数据会互相妨碍。Windows 安装包的最后一页会说明这一点，并指出是哪个文件。把另一个卸载，再新开终端：

```bash
pip uninstall the-harness        # 或：uv tool uninstall the-harness
```

## 截图

Windows 按 `Alt+A`，macOS 按 `⌃⌘A`，或点输入框上方的剪刀。窗口打开过一次之后，别的程序在前台时快捷键也有效；
如果这个快捷键已被别的程序占用，就只能点剪刀。

Windows 上各个屏幕会定住：点一个窗口或拖出一块区域，可以移动、调整大小、标注，然后复制或插入消息。
`Esc` 或右键每次退一步。macOS 上由系统的选择工具框选，再在应用里标注；第一次使用要在
“系统设置 › 隐私与安全性 › 录屏”里允许 The Harness。

## 托盘

关掉窗口后 The Harness 留在托盘里（macOS 上是菜单栏，同时程序坞图标下仍保留运行小点：点击程序坞图标可重新打开窗口，右键提供 **打开 The Harness**、**暂停 / 继续** 与 **退出**）。托盘菜单有 **打开 The Harness**、**暂停**（agent 不再被唤醒、不再动作；渠道保持连接，期间发生的事在恢复后处理）、**开机时启动** 和 **退出**（进行中的动作以"已取消"结束，之后 agent 停止，直到你打开应用或再次登录；在 macOS 上按 `Cmd+Q` 或在程序坞点 **退出** 效果相同）。只有你必须决定或知道的事才发系统通知：等你批准的请求、花费到达额度、失败或结果未知的动作，以及渠道登录过期。托盘菜单和这些通知用的是应用的语言（**设置 › 通用 › 语言**），没有指定时跟随系统。

## 启动不了的时候

The Harness 启动不了时，窗口里会直接说明，而不是一直停在“正在启动”：出了什么问题、怎么办、日志在哪，并带 **重试** 和 **打开日志**。这包括第一次启动时自带的扩展包没装上、后台服务在启动时停了或迟迟没有应答，以及数据目录被更新的版本用过（安装最新版的应用即可，数据原样保留）。如果它在没有窗口的时候在后台停了，会有一条系统通知；打开窗口时它会重新启动。

## 更新

应用从 GitHub Releases 自动更新。每个更新在安装前都用 The Harness 的更新密钥校验，这和代码签名是两回事。

### 开发版渠道

**The Harness Dev** 是用最新代码构建的版本，用来在发布之前试用改动。它是和 The Harness 并存的独立应用，就像 VS Code Insiders 之于 VS Code，两者可以同时安装、同时打开：

| | The Harness | The Harness Dev |
|---|---|---|
| 图标 | 青色光标 | 琥珀色光标 |
| 终端命令 | `harness` | `the-harness-dev` |
| 你的数据 | `~/.harness` | `~/.harness-dev` |
| 它安装的东西 | `~/.cache/harness` | `~/.cache/harness-dev` |
| 更新来源 | 最新的正式发布 | [`dev` prerelease](https://github.com/EvolvingLMMs-Lab/the-harness/releases/tag/dev) |

它和 The Harness 不共用任何东西：第一次打开时走它自己的首次引导，模型要单独配置。从 `dev` prerelease 手动安装一次（macOS Apple 芯片也可以用 `brew trust --cask EvolvingLMMs-Lab/tap/the-harness@dev` 和 `brew install --cask EvolvingLMMs-Lab/tap/the-harness@dev`），之后每当有更新的构建，它会提示 **重启以更新**。它本来就不稳定。

## 不开窗口安装

只能通过 SSH 连接的电脑：

```bash
# Linux（.deb），之后以拥有这个 agent 的用户运行
sudo apt install ./The.Harness_X.Y.Z_amd64.deb
the-harness host install
sudo loginctl enable-linger "$USER"
```

```powershell
# Windows：为当前用户安装，并打开登录时启动
.\The.Harness_X.Y.Z_x64-setup.exe /S
```

## 卸载

按系统删除应用的方式卸载（Windows：**设置 › 应用**；macOS：把它从 **应用程序** 移到废纸篓，或运行 `brew uninstall --cask the-harness`；Linux：`sudo apt remove the-harness`，或删掉 AppImage）。在 Windows 上，登录项和 PATH 里的那一项会一起移除。在 macOS 和 Linux 上先运行 `the-harness host uninstall` 删掉登录项；在 macOS 上还要先选 **从 PATH 中卸载“harness”命令** 删掉链接。你的数据留在 `~/.harness/`，和 `pip uninstall` 一样。换过目录的登录项，要在卸载应用之前，用同样的 `HARNESS_DATA` 和 `HARNESS_HOME` 运行 `the-harness host uninstall` 移除。
