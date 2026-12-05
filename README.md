# Antigravity 网络启动器

一个专为 Google Antigravity 设计的代理启动器（支持 macOS 和 Windows）。

它直接复用 Clash Verge 的订阅和 Mihomo 核心，**只为 Antigravity 单独开启本地代理**，不影响电脑上其他软件的网络设置，也不需要开启系统代理或 TUN 模式。

## 主要功能

- **独立代理，互不干扰**：仅 Antigravity 使用专用代理，其他应用沿用原有网络；退出 Antigravity 后自动关闭并清理代理。
- **自动挑选可用节点**：启动前自动检测节点的 Google 连通性、地区和模型可用性，优先尝试上次成功的节点。
- **支持直接启动**：跳过模型验证，直接用所选节点打开 Antigravity，适合首次登录。
- **运行中随时切换节点**：对话卡住时无需重启客户端，在启动器中即可测试并热切换到其他节点。

## 使用前准备

- [Antigravity](https://antigravity.google/download)
- [Clash Verge](https://github.com/clash-verge-rev/clash-verge-rev/releases/latest)（需在里面导入至少一个可用订阅）
- Python 3.9 及以上（仅 macOS 及 Windows 源码安装需要；Windows 直接下载 `.exe` 可免装）
- **可选**：[官方 Antigravity CLI](https://antigravity.google/docs/cli/getting-started)（用于验证启动和会话中切换节点；不安装也可使用「直接启动」）

> 启动器内置 **「环境设置…」**，可一键检查以上依赖并打开官方下载页；Windows 下还支持手动指定程序和订阅目录。

## 安装

### macOS（macOS 13 及以上）

打开终端，克隆仓库并运行安装脚本：

```bash
git clone https://github.com/CaiChengWang/antigravity-launcher.git
cd antigravity-launcher
./install.sh
```

- 无需 `sudo`，会自动安装到 `~/Applications`、创建桌面快捷方式并打开启动器。
- 首次运行如提示缺少编译工具，先执行 `xcode-select --install`，完成后再运行 `./install.sh`。
- 如只需安装、暂不自动打开窗口，可运行 `./install.sh --no-open`。

### Windows（Windows 10 / 11）

- **方式一：直接下载运行（推荐）**  
  前往 [Releases](https://github.com/CaiChengWang/antigravity-launcher/releases/latest) 下载 `Antigravity-Launcher-Windows-x64.exe`，双击即可使用，无需安装 Python 或 Git。
- **方式二：源码安装（自动创建桌面快捷方式）**  
  确认已安装 Python 3.9+（含 Tcl/Tk，官方安装包默认自带），克隆仓库后运行：

  ```cmd
  git clone https://github.com/CaiChengWang/antigravity-launcher.git
  cd antigravity-launcher
  install.cmd
  ```

  无需管理员权限，会自动配置运行环境、创建桌面快捷方式并打开启动器（仅安装不打开可加 `--no-open`）。

## 使用方法

### 1. 首次使用 / 登录

1. 打开启动器（桌面快捷方式或下载的 `.exe`），确认已读取到 Clash Verge 订阅（刚导入订阅可点 **「刷新」**）。
2. 选择订阅和节点，点击 **「直接启动 / 首次登录」**，在打开的 Antigravity 窗口中完成登录。
3. 如希望后续使用自动模型检测，安装官方 CLI 后点击 **「登录官方 CLI…」** 完成一次登录即可。

### 2. 日常启动

- 先确保 Antigravity 已完全退出，然后打开启动器，点击 **「自动尝试节点并启动」**。
- 启动器会依次检测节点并自动打开 Antigravity；若一轮未找到可用节点，可点击 **「继续尝试剩余节点」**。
- 模型验证会发送极简测试请求，消耗少量额度；如不想验证，可随时点击 **「直接启动 / 首次登录」**。

### 3. 对话卡住时切换节点

- 保持 Antigravity 运行，再次打开启动器。
- 选择其他节点或 **「自动尝试其他节点」**，点击 **「切换节点」**。当前会话会继续使用原节点。启动器在独立代理中检查候选节点的网络、地区和模型回复，每轮最多 3 次模型测试，会使用少量额度。只有官方 CLI 回复 `AGY_OK` 且观察到候选节点的模型服务连接后，才会切换。
- 切换成功后回到 Antigravity 重试请求即可（切换会断开旧连接，可能中断正在生成的回复）。

## 更新

- **Windows（独立 `.exe`）**：前往 [Releases](https://github.com/CaiChengWang/antigravity-launcher/releases/latest) 下载最新版替换即可。
- **macOS / Windows 源码安装**：在仓库目录执行 `git pull --ff-only`，再重新运行 `./install.sh`（macOS，替换前会自动备份旧版）或 `install.cmd`（Windows）。

---

<sub>随附 PyYAML 的开源许可位于 [`Resources/yaml/LICENSE`](Resources/yaml/LICENSE)。</sub>
