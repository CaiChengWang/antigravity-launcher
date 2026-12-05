# Antigravity 网络启动器

为 macOS 上的 Google Antigravity 单独运行 Clash Verge 自带的 Mihomo。支持启动前检测节点、首次登录直接启动，以及在当前会话中切换节点。公司内网沿用 macOS 路由。

## 新 Mac 快速安装

在 macOS 13 或更新版本的 Mac 上打开终端，执行：

```bash
git clone https://github.com/CaiChengWang/antigravity-launcher.git
cd antigravity-launcher
./install.sh
```

已经克隆过仓库，直接在仓库目录运行 `./install.sh` 即可。首次使用 Git 或 Swift 时，macOS 可能提示安装 Apple Command Line Tools，也可运行 `xcode-select --install` 后再继续。

脚本按本机芯片编译、签名并校验启动器，安装到 `~/Applications`、创建桌面快捷方式，并打开设置窗口。安装到当前用户目录即可，无需 sudo。窗口中可检查 Antigravity、Clash Verge、Python 3.9+ 和可选的官方 CLI，并打开对应的官方下载页面。新机在 Clash Verge 中导入自己的订阅，然后从启动器选择「直接启动 / 首次登录」，在官方窗口自行登录。

## 更新

```bash
git pull --ff-only
./install.sh
```

替换已有启动器前会在 `~/Library/Application Support/Antigravity Launcher/Backups/` 保存旧版。只安装而暂时不打开窗口可运行 `./install.sh --no-open`。

## 日常使用

- 「自动尝试节点并启动」会验证网络和模型，模型测试会消耗少量额度。
- 会话卡住时再次打开启动器，选择同一订阅中的节点或「自动尝试其他节点」，再点「切换节点」。切换后可重试卡住的请求。
- 在「Git 换机安装…」中可以复制新机安装命令、检查依赖。订阅和登录信息由各台 Mac 自行管理。

## 源码

`Resources/Source/` 包含原生窗口和安装逻辑。`Resources/launcher.py` 管理代理、检测和会话切换。`./build.sh` 只生成 `build/Antigravity 网络启动器.app`。随包 PyYAML 的许可位于 `Resources/yaml/LICENSE`。
