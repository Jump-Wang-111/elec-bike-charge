# 贡献指南

欢迎给这个项目报告问题、提改进建议、改代码和文档。项目由安卓 App 和服务端两个组件组成。

## 先了解项目

仓库主要分为下面几个目录：

- `android/`：安卓 App，使用 Kotlin 和 Jetpack Compose。
- `server/`：服务端，使用 Python。它和服务器上的 `/opt/evcharge/` 一一对应。
- `tools/`：本机上用的工具，包括连接服务器、部署、发布和公开前的密钥检查。
- `tests/`：测试代码和演练脚本。
- `research/`：调研用的脚本。
- `docs/`：项目文档。

每个机制怎么做的、怎么验证的、做事要守的规矩，都在 `docs/事故复盘与机制契约.md`。改一块代码之前，先读它对应的那一章。

## 开发环境

App 要用 JDK 17 和 Android SDK（`compileSdk 35`）。Gradle 用仓库自带的 Wrapper（8.9）。
把 `android/local.properties.example` 复制成 `android/local.properties`，填上本机的 SDK 路径，然后构建：

```
cd android
./gradlew :app:assembleDebug          # Windows: gradlew.bat :app:assembleDebug
```

离线地图的瓦片包不在仓库里，高德地图的使用条款不允许再分发。没有它也能构建，只是包里没有离线地图。
App 的行为测试在模拟器上跑。测试在 `tests/app/`，说明见 `tests/README.md`。

服务端和本机工具要用 Python 3.10 以上，自检和演练只用标准库。本机的两个工具有额外的依赖：

- `tools/vps.py` 要装 `paramiko`。
- `tools/make_setup_qr.py` 要装 `qrcode` 和 `pillow`。

推送令牌的自检（`selftest_push.py`）和 `tests/tools/` 下的同步、安装两个演练只能在 Linux 上运行，Windows 上用 WSL；自动登录脚本的演练（`rehearse_keepalive.py`）不用 root，Windows 上直接能跑。

## 提交之前

在项目根目录运行下面这些命令：

```
python -I server/selftest_token_store.py
python -I server/selftest_renew.py
python -I server/selftest_fetch_devices.py
python -I server/selftest_push.py
python -I server/selftest_wx_screen.py
python -I server/selftest_token_probe.py
python -I tests/tools/rehearse_keepalive.py
python -I tools/check_paths.py
python -I tests/tools/selftest_vps_streams.py
python -I tools/check_public.py --staged
```

最后一条检查暂存的内容里有没有密钥、密码、内网地址这类不该公开的值。它只报告出现在哪个文件，不显示内容，退出码 0 才提交。
它要读取本机的 `config/secrets.json`，没有的话照 `config/secrets.example.json` 复制一份、填上占位的值就能跑。
改了文档之后，再跑 `python -I tools/doc_links.py`。它核对文档里的链接和反引号里写的仓库路径是不是都指向存在的文件。

改了 `tools/sync_server.py`，要再跑同步工具的演练（`tests/tools/rehearse_sync.py`）。
改了 `server/setup/install.py`，要再跑安装脚本的演练（`tests/tools/rehearse_install.py`）。
改了 `server/wechat_keepalive.sh` 或 `server/wx_screen.py`，要再跑自动登录脚本的演练（`tests/tools/rehearse_keepalive.py`）和 `selftest_wx_screen.py`。
用法写在各自文件的开头和 `tests/README.md` 里；前两个演练要在 Linux 上以 root 运行。

下面的东西不入库，完整名单和理由在 `.gitignore` 里：

- 高德地图的瓦片包和生成它的脚本。
- 密钥和密码，仓库里只留 `*.example.json` 模板。
- 反编译的小程序代码和抓来的网页。
- 安装包和构建产物。
- 测试截图。

提交说明用中文，写清楚改了什么、为什么改、验证到什么程度。

## 合并请求和 CI

在分支上改动，开 pull request。每次推送和每次 pull request 都会跑 CI（`.github/workflows/ci.yml`，GitHub 的 `ubuntu-24.04`），
一共三个任务，都不连任何服务器：

- 服务端自检：跑 `tools/check_paths.py`（核对脚本里按位置算出来的路径是不是都存在）和前面六个自检，
  最后核对自检有没有在 `/tmp` 里留下东西。
- App 构建：用 Gradle Wrapper 构建一次。仓库里没有瓦片包，这一步只说明代码能构建。
- 部署工具演练：跑 `tests/tools/rehearse_sync.py`、`tests/tools/rehearse_install.py`、`tests/tools/rehearse_keepalive.py` 和 `tests/tools/selftest_vps_streams.py`。

CI 通过、有人评审之后再合并。报告问题时，在仓库的 issue 里写清楚现象、怎么复现、用的是哪个版本。

## 写代码时遵守的约定

- 部署、发布、安装这一类脚本，不带参数只核对，带 `--run` 才真正执行。
  执行前要备份，失败时自动回到之前的状态，并打印回滚命令。
- 失败时要在输出里写清楚失败在哪一步、执行了哪条命令、命令输出了什么。
  不用一层套一层的兜底，每一次成功和失败都要能解释清楚。退出码 0 表示成功，不是 0 时原因要在输出里。
- 本机的工具把自己的提示和出错信息写到标准错误，标准输出只放数据。别人会把标准输出当数据解析。
- 密钥不写在源码里。读密钥的文件不入库，仓库里放模板（`config/secrets.example.json`、`server/secrets.example.json` 等）。
- 不在文档和代码里写死会变的数字，比如充电桩的台数。
- 改了代码，之前测过的安装包就不算数了，要重新构建、重测、重新发布。
  测过的包、交付的包、发布的包必须是同一个文件。

## 测试

- 服务端每个机制都有自检（`server/selftest_*.py`）。自检只用本机的回环地址和临时目录，不联网。
- 部署和安装这一类脚本要有演练（`tests/tools/`）：把 `systemd`、`apt-get` 这些系统命令换成假的，
  在临时目录里把脚本真的跑一遍，覆盖成功、各种失败、重新运行。
- 假命令的回答要抄真实命令在目标机器上的输出，不要照着脚本里的判断编。
  脚本判断错了，照着编的假命令发现不了。
- 自检和演练不许在 `/tmp` 里留下东西。
- 新增一个机制时，同时加上它的自检或演练。
- 不带离线地图的安装包（放进 GitHub Release 的那一种）要跑 `tests/app/release_smoke.py`：点“查看位置”不闪退，页面写明“这个安装包里没有离线地图”。回归测试里的“查看地图”默认地图在，所以这一项要单独跑。

## 文档

- 机制、实测数据、事故的教训、做事的规矩，记在 `docs/事故复盘与机制契约.md`。
- 事故的经过和排查过程，记在 `docs/事故经过摘录.md`。
- 服务端的接口，记在 `docs/API文档.md`。
- 部署的做法，写在 `docs/服务端部署.md`。
- 每个版本在 `CHANGELOG.md` 里记一条。
- 语言直白，不用比喻，读者是第一次接触这个项目的人。

## 发布（维护者）

### App 的新版本

1. 改版本号：改 `android/app/build.gradle.kts` 里的 `versionCode`（整数，每次发布加 1）和 `versionName`（给用户看的版本名）。
   也能在构建时用 Gradle 属性 `evchargeVersionCode` 和 `evchargeVersionName` 传进来。
2. 在一个只含入库内容的干净克隆里从头构建。签名要用一直用的那一把密钥
   （在 `android/local.properties` 里用 `evcharge.debugKeystore` 指定，不在仓库里）。Android 只允许用同一把密钥签过的包覆盖安装。
   带离线地图的包只能在有地图文件的目录里构建，这时要先 `gradlew clean` 再构建：接着上一次的产物增量构建出来的包，和从头构建的不是同一个程序，
   不能交付（2026-12-22 实测，见契约文档第八章“交付的包必须是从头构建的”）。`clean` 会删掉 `android/app/build/test_apks/`，先把它挪出去。
3. 核对安装包：从包里读版本号，核对签名证书的指纹。同一个源码每次构建出来的安装包 SHA-256 都不同，不能直接比校验值。
   要用下面的命令证明两个包是同一个程序：

   ```
   python -I tools/compare_apk.py <新构建的安装包> <测过的安装包>
   ```

4. 在模拟器上跑 `tests/app/` 里的测试。回归测试是 `tests/app/regress.py`。
   测试用的包、最后交付的包、发布到服务器上的包必须是同一个文件。
5. 发布到服务器（App 内更新靠它）：

   ```
   python -I tools/publish_apk.py <安装包> --notes "更新内容"
   ```

   这个工具在本机核对包名、版本号和签名，并计算大小和 SHA-256。包名必须是 `com.jumpwang.evcharge`，
   版本号必须比服务器上现在发布的大。
   上传之后让服务器再核对一遍大小和 SHA-256，对得上才启用。
6. 给这个提交打标签，名字是 `v` 加版本名（例如 `v1.3.4`）。
7. 在 `CHANGELOG.md` 里写这一版的改动。
8. GitHub Release 附上安装包和它的 SHA-256。这个安装包不带离线地图（仓库里没有瓦片包），用下面的命令从干净克隆里构建并核对。
   `--tested` 后面是第 4 步测过的那个包：

   ```
   python -I tools/build_release_apk.py v<版本名> --tested <测过的安装包>
   ```

   产物在 `dist/release-<版本名>/`：`evcharge-<版本名>.apk`、它的 `.sha256`、构建说明 `BUILD.txt`，以及和测过的包的比较结果 `compare.txt`。
   比较结果里，条目的差别应当只有离线地图那一个文件，dex 逐行相同。
   这个包和测过的包不是同一个文件，放进 Release 之前要在模拟器上再测它。先装上它，服务器地址用 `tests/app/set_real_relay.py` 指向真实服务器，然后：

   ```
   python -I tests/app/real_server_test.py
   python -I tests/app/release_smoke.py
   python -I tests/app/regress.py crashes
   ```

   测过的那一个文件才是放进 Release 的。

   建 Release 用 `tools/github_release.py`，本机没有装 `gh` 也能做：

   ```
   python -I tools/github_release.py v<版本名> --notes <说明文件> --asset dist/release-<版本名>/evcharge-<版本名>.apk --asset dist/release-<版本名>/evcharge-<版本名>.apk.sha256
   ```

   不带 `--run` 时只核对，加 `--run` 才执行。它要求远程 `main` 最新的 CI 已经通过；先建草稿、上传并核对，全部通过才发布，
   最后把安装包从公开的地址下载回来再核对一遍。它用的凭据就是 `git push` 用的那一份。
   `SECURITY.md` 里写的“私下报告漏洞”也是它顺手确认打开的。

### 服务端

先提交改动。然后在本机的项目根目录运行：

```
python -I tools/sync_server.py
python -I tools/sync_server.py --run
```

第一条只核对，第二条才同步。同步会备份、等安全窗口、换入文件、重启受影响的服务并检查，不通过就回滚。
做法和回滚命令见 `docs/服务端部署.md` 的“更新服务端”。

看服务器的输出之前先打码，让原始输出直接进管道、不落到文件里：

```
python -I tools/vps.py run "<命令>" | python -I tools/mask_out.py - -
```

`tools/mask_out.py` 把服务器地址、密码、密钥、邮箱账号这类值换成占位，每次运行前先自检。做法写在它的开头。

### 全校名单

名单在 `server/school_piles.json`。改完之后运行：

```
python -I tools/publish_piles.py
python -I tools/publish_piles.py --run
```

第一条只核对并和服务器上现在的名单比较，第二条才发布。发布之后装了 App 的人下次打开就能拿到新名单，不用发新版本。
