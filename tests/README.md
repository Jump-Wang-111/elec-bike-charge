# tests/

本机的测试。除了名字里带 `real_` 的三个脚本，全部不碰真实服务器和真实的充电平台。
这三个脚本是对真实服务器做的端到端测试，只在要发布新版本之前手动运行（地址和密钥从本机不入库的 `config/secrets.json` 读）。

## server/ —— 本机的测试用令牌服务

| 文件 | 作用 |
|---|---|
| `test_server.py` | 把仓库 `server/` 的令牌服务**原样**放进系统临时目录的一个"服务器目录"（结构和服务器上的 `/opt/evcharge` 相同），换成测试密钥和测试端口 18734，在本机前台运行。同一个进程里带着一个模拟的充电桩平台（18736）。不替换源码里的任何路径和密钥：源码里本来就没有密钥 |
| `mock_platform.py` | 模拟的充电桩平台：只实现 App 用到的三个接口，可以按控制文件制造故障，记录收到的每个请求 |
| `fault_proxy.py` | 夹在模拟器和测试服务之间的转发器（18735 → 18734），按控制文件让请求失败（502/503/504/429、断开、挂着不回、截断、拒绝连接），用来验证 App 的重试规则 |

运行目录是系统临时目录的 `evcharge_test_service/`（`server/` 相当于服务器目录，`app/` 里放测试用的更新包发布，模拟平台的日志和控制文件也在那里）。

```
python -I tests/server/test_server.py            # 启动（加 --fresh 先清掉运行中产生的数据）; Ctrl+C 停止
```

模拟器里的 App 把服务器地址设成 `http://10.0.2.2:18734/?key=selftest-key-0123456789`（测试密钥是公开的假密钥）之后，
它的查询和上传都落在这个服务上。

## app/ —— 模拟器上的测试

先启动模拟器和上面的测试服务（`real_*` 除外），再在项目根目录运行。`drive.py` 是操作 App、读界面文字的公共模块。

| 文件 | 作用 |
|---|---|
| `build_apks.py` | 构建"App 内更新"要用的两个安装包（代码相同，只差版本号） |
| `reset.py` | 重新构建之后，把测试基础包重新装进模拟器，并在测试服务上撤掉旧的发布、重新发布正式包 |
| `release.py` | 管理测试服务上的"App 更新"发布（用 `server/app_release.py`） |
| `retry_test.py` | 测试 App 1.3.0 的"查询全部经由服务器"和重试规则：用 `fault_proxy.py` 制造各种失败，核对卡片上的文字、重试次数和原因 |
| `qr_test.py`、`qr_images.py` | 扫码添加充电桩：设备码、插口码、重复添加、平台不认识、不是充电桩的二维码等；测试图片由 `qr_images.py` 生成（链接格式和平台桩上贴的相同），另有一张真实的面板照片（在 `fixtures/`，不入库；没有时这一项写"跳过"） |
| `regress.py` | 回归：把原有的几项功能各走一遍（首页、全校页、按距离排序、记录位置），并在最终的包上核对崩溃日志 |
| `release_smoke.py` | 给不带离线地图的安装包用（放进 GitHub Release 的那一种，用 `tools/build_release_apk.py` 构建）：点“查看位置”不闪退，页面写明“这个安装包里没有离线地图”。回归里的“查看地图”默认地图在，所以这一项单独跑 |
| `collect_fix.py`、`expect_fix.py`、`cmp_sort.py` | 全校页"按距离排序"的核对：读出 App 显示的顺序，和独立计算的结果逐行比对 |
| `locate.py`、`post.py` | "记录位置"的辅助：在记录页面上点"开始定位"后推模拟位置；不经过 App 直接往测试服务传一条现场记录 |
| `cut_proxy.py` | 测 App 内更新下载用的断线转发器：在指定字节数后掐断连接、头几次拒绝连接，验证断点续传和重试（单独运行，`--cut`、`--fail-first`） |
| `gateway_test.py` | 经公网下载服务器上的安装包，测它稳不稳、快不快（发布新版本之前用） |
| `set_real_relay.py` | 把模拟器里 App 的服务器地址改成真实服务器的公网地址（含密钥），在下面三个测试之前运行 |
| `real_server_test.py` | 对真实服务器的端到端测试（查询、全校名单；只读，不上传） |
| `real_update_test.py` | 对真实服务器走一遍 App 内更新（装旧版 → 下载 → 安装成新版） |
| `real_scan_test.py` | 对真实服务器走一遍扫码添加（用的是真实的充电桩面板照片，在 `fixtures/`，不入库） |

## emulator/ —— 操作模拟器的小工具

`emu.py` 做截图、列出控件、点击、输入、滑动；`ui.py` 有和 `emu.py` 相同的命令，另加几个。
`mock.py` 往模拟器的模拟定位来源里放一个位置；`setup` 先给 adb shell 模拟定位的许可、再建两个测试来源——系统设置里的"重置应用偏好设置"会把这个许可清掉，2026-12-04 实测；
它的任何一条命令在模拟器上出错，都以退出码 1 结束并打印系统的报错。
`home.py` / `school.py` / `home_del.py` / `home_rename.py` 做首页和全校页的排序测试、删除、改名。
adb 的位置从 `android/local.properties` 读，截图存到 `shots/`（不入库）。

## tools/ —— 部署工具和安装脚本的演练、连接工具的自检

`tools/sync_server.py` 生成的服务器脚本，在这里用临时目录和假的命令（`fake_cmds.py`：systemctl、curl、ss、journalctl、iptables）
真的运行一遍：换入、回滚、各种失败下的自动回滚、不在安全窗口时等待。
不连服务器、不联网。要以 root 运行（文件的属主要设成 root），所以在 WSL 里跑：

```
git ls-files server > <临时文件>
MSYS_NO_PATHCONV=1 wsl -u root python3 tests/tools/rehearse_sync.py   /mnt/<盘>/.../<项目根目录> <临时文件在 WSL 里的路径>
```

每次推送时 CI（ubuntu，`sudo`）也会跑这个演练。改了 `tools/sync_server.py` 之后要跑一遍：本机的语法检查抓不到"做到一半出错"这类问题。

`rehearse_install.py` 演练服务端安装脚本 `server/setup/install.py`（用法见 `docs/服务端部署.md`）。它不往 PATH 里放假命令，
而是把安装脚本里“执行命令的那一层”整个换成假的（在 Python 里直接替换）：apt-get、useradd、systemctl、certutil 这些每一条调用都由演练回答并记录下来，
回答不了的就报错，所以一条真的系统命令都不会运行。文件、目录、属主、权限、链接是真的，建在 `/tmp` 下的临时目录里。检查的情境：
空机器上只核对；`--run` 按十二步的顺序装完；装完再运行一次不做任何改动；装完只核对；一开始就退出的三种情况；装系统包、装依赖、代理不生成证书、
令牌服务不应答这四种中途失败（停下并写明之前做了哪些改动，排除之后从那一步继续）；已有的 `secrets.json` 不改、不显示；
已经部署过的服务器上拒绝覆盖；系统不是 Ubuntu 22.04；已经在但不对的东西不去“修”；证书库不存在时先建后加，代理换了证书时先删后加。

```
git add server/setup            # 让安装脚本进入暂存区(git ls-files 才列得出它)
git ls-files server > <临时文件>
MSYS_NO_PATHCONV=1 wsl -u root python3 tests/tools/rehearse_install.py /mnt/<盘>/.../<项目根目录> <临时文件在 WSL 里的路径>
```

每次推送时 CI 也会跑它。改了 `server/setup/install.py` 之后要跑一遍：第一次跑的时候它抓出了安装脚本的五个问题，都是读代码没有看出来的
（契约文档第八章“安装脚本”）。

`rehearse_keepalive.py` 演练自动登录脚本 `server/wechat_keepalive.sh`：用 bash 真的运行它，但把 xdotool、import、python3 换成假的放在 PATH 的最前面，
两张国放进临时目录（环境变量 `WX_SHOT_DIR`），所以不截真的屏、不点真的鼠标。假的 import 是 `fake_wx_import.py`：按每个情境“屏幕的样子”
（几个长方形、一个像二维码的格子图、一个圆环加一行字；坐标都在整块屏幕上）画出被截的那一块，写成每一行换一种过滤方式的 PNG，让脚本里的解码把五种过滤都走到。
检查的情境：主窗口在；没有窗口；登录界面（点在按钮的实际位置上，按钮不在老脚本写死的位置时也是）；先是提示框的 OK 再是登录按钮（两下各点各的）；
二维码界面（不点，二维码那一块单独存成 192x192 的图）；窗口比二维码那一块还小；等待确认的界面；认不出的界面；点了两下还有按钮；截图不成功；取不到窗口的位置；
假的 import 遇到别的写法的调用要拒绝。带 `--real-shots <目录>` 时再加一项：拿两张 1280x800 的真实整屏截图（`before.png`、`after.png`，不入库，图上有帐号的昵称）走一遍。
不连服务器，不用 root，Windows 和 Linux 都能跑（这台 Windows 上 `python3` 这个名字指向应用商店的占位程序，所以演练里把它也指到跑演练的解释器）：

```
python -I tests/tools/rehearse_keepalive.py
```

每次推送时 CI 也会跑它。改了 `server/wechat_keepalive.sh` 或 `server/wx_screen.py` 之后要跑一遍：2026-12-22 第一次跑的时候它抓出了脚本的一个问题
（xdotool 没有回答窗口位置时，脚本以“未定义的变量”的错误退出，而不是报告 `no_window_geometry`）。

`selftest_vps_streams.py` 核对 `tools/vps.py` 的输出约定：标准输出里只有远程命令的标准输出，连接工具自己的提示（第一次没连上、已上传……）
和远程命令的标准错误都在标准错误。连接模块换成假的，模拟第一次连接超时、密码被拒、一直连不上；再用一个假的 `vps.py` 把调用它的三个工具
各走一遍：发布名单的工具（只核对、发布、服务器上核对不通过），部署工具（只核对、`--run`、换入没有成），发布 App 的工具（问服务器上现在的发布）。
后两个工具是把两个流合在一起读的，自检核对提示排在数据的前面或后面时它们读出的结果都不变。
不连服务器，不用 root，Windows 和 Linux 都能跑：

```
python -I tests/tools/selftest_vps_streams.py
```

每次推送时 CI 也会跑它。改了 `tools/vps.py`、`tools/publish_piles.py`、`tools/sync_server.py` 或 `tools/publish_apk.py` 之后要跑一遍（约定见契约文档第八章“程序的输出”；起因的经过见 `docs/事故经过摘录.md`）。

## fixtures/ —— 测试用的样本（不入库）

微信界面的样本截图（`selftest.py` 用）、充电桩面板的照片（`real_scan_test.py` 用）。
