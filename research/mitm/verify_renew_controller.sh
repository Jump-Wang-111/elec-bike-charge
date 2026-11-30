#!/bin/bash
# 续期控制器的受控验证(2026-11-30 首次运行; 改了 renew.py、platform_check.py、netcheck.py、notify.py 之后可以再跑)。
# 三件事, 都不改动线上的配置、拦截规则和文件:
#   1. notify   用装好的 notify.py 发一封测试邮件(只登录邮箱一次)
#   2. address  自动跟上平台换地址: 用真实的 renew.py、platform_check.py, 读"小程序包的副本", 配置文件和规则脚本换成临时文件
#   3. outage   本机断网的判定: 临时加一条"mitm 用户的出站连接一律拒绝"的规则, 让换令牌真的失败一次(只试 1 次),
#               看是不是判成"网络波动"、不发通知; 无论成败, 退出时都删掉这条规则
# 用法(vps.py sh 运行): verify_renew_controller.sh [all | notify | address | outage]     默认 all
set -u
WHAT="${1:-all}"
want() { [ "$WHAT" = all ] || [ "$WHAT" = "$1" ]; }
D=$(mktemp -d /tmp/zc_drill.XXXXXX)
cleanup() { rm -rf "$D"; }
trap cleanup EXIT
echo "=== 开始 $(date -u +%T) UTC; 令牌记录: $(python3 -c "import json,time; d=json.load(open('/opt/mitm/data/last_token.json')); print('%d 秒前换的' % int(time.time()-d['ts']/1000))")"

if want notify; then
    echo "=== 1. 通知: notify.py test(发一封测试邮件)"
    python3 /opt/mitm/notify.py test; echo "   退出码 $?"
fi

if want address; then
    echo "=== 2. 自动跟上平台换地址(真实的小程序包副本 + 临时的配置文件、规则脚本)"
    U=$D/users/u1/applet/packages/wx4585a754e4a51df5/58
    mkdir -p "$U"
    REAL=$(python3 /opt/mitm/platform_check.py | python3 -c "import json,sys; print(json.load(sys.stdin)['path'])")
    cp "$REAL" "$U/__APP__.wxapkg"
    echo '{"api_base": "https://mini.99cda.com/cda-mini-program/"}' > "$D/platform.json"      # 模拟"配置里还是旧地址"
    printf '#!/bin/bash\necho "规则脚本被调用了, 参数: $@" >> %s/calls.txt\n' "$D" > "$D/fake-iptables.sh"
    chmod 755 "$D/fake-iptables.sh"
    CONF_BEFORE=$(sha256sum /opt/evcharge/platform.json | cut -c1-16)
    NAT_BEFORE=$(iptables -t nat -S OUTPUT | grep -- '--comment evcharge-mitm' | sha256sum | cut -c1-16)
    echo "   小程序包副本: $U/__APP__.wxapkg ($(stat -c %s "$U/__APP__.wxapkg") 字节); 临时配置里是旧地址"
    EV_MP_PACKAGES="$D/users" EV_PLATFORM_CONF="$D/platform.json" EV_IPTABLES="$D/fake-iptables.sh" python3 - <<'PY'
import sys, time
sys.path.insert(0, "/opt/mitm")
import renew, push_token


class Ops(renew.Ops):
    """点开小程序、推送、通知换成假的(不打扰微信、不真的发邮件); 自动检查地址是真的(读环境变量指向的副本和临时文件)"""
    calls = 0

    def __init__(self):
        self.RENEW_STATE = "/tmp/zc_drill_renew_state.json"

    def poke(self):
        Ops.calls += 1
        return 0, "  poke: windows: [Weixin,车充安充电助手,]\nDONE"

    def read_token(self):
        if Ops.calls >= 2:          # 地址改完之后的那一次重试"截到了令牌"
            return {"openId": "oTEST", "authorization": "tokTEST", "ts": int(time.time() * 1000),
                    "probe_code": "00", "probe_msg": "查询成功", "pushed": False}
        return None

    def push(self):
        return push_token.Result(False, True, "推送成功(模拟)")

    def notify(self, subject, body):
        print("NOTIFY(模拟): " + subject)
        print(body)

    def mp_log(self, since):
        return []

    def mitm_log(self, since):
        return []


rc = renew.run(Ops())
print("EXIT", rc)
PY
    echo "   临时配置文件现在的内容: $(cat "$D/platform.json" | tr '\n' ' ' | cut -c1-120)"
    echo "   临时的规则脚本: $(cat "$D/calls.txt" 2>/dev/null || echo '没有被调用!')"
    rm -f /tmp/zc_drill_renew_state.json
    echo "   线上的配置文件没有变: $([ "$(sha256sum /opt/evcharge/platform.json | cut -c1-16)" = "$CONF_BEFORE" ] && echo 是 || echo 否!)"
    echo "   线上的拦截规则没有变: $([ "$(iptables -t nat -S OUTPUT | grep -- '--comment evcharge-mitm' | sha256sum | cut -c1-16)" = "$NAT_BEFORE" ] && echo 是 || echo 否!)"
fi

if want outage; then
    echo "=== 3. 本机断网的判定(临时规则: mitm 用户的出站连接一律拒绝; 只试 1 次)"
    COMMENT=zc-drill-outage
    unblock() {
        while iptables -D OUTPUT -m owner --uid-owner mitm -m comment --comment $COMMENT -j REJECT 2>/dev/null; do :; done
        echo "   临时规则已删除, 残留 $(iptables -S OUTPUT | grep -c -- $COMMENT) 条"
    }
    trap 'unblock; cleanup' EXIT
    iptables -I OUTPUT -m owner --uid-owner mitm -m comment --comment $COMMENT -j REJECT || { echo "STOP: 加不上临时规则"; exit 1; }
    echo "   加上了: $(iptables -S OUTPUT | grep -- $COMMENT)"
    echo "-- 以 mitm 用户的身份做连通性检查(应当: 本机断网)"
    runuser -u mitm -- /usr/bin/python3 /opt/mitm/netcheck.py
    # 不用 root 再查一遍: 拦截规则把"mitm 用户以外"发往平台的连接都送进代理, root 查出来的是"经过代理通不通", 没有对照意义
    echo "-- 真的换一次令牌, 只试 1 次(应当: network, 不发通知, 退出码 1)"
    python3 - <<'PY'
import sys
sys.path.insert(0, "/opt/mitm")
import renew


class Ops(renew.Ops):
    """其余都是真的: 真的点开小程序、真的做连通性检查; 只有通知换成假的"""
    RENEW_STATE = "/tmp/zc_drill_renew_state.json"
    mails = []

    def notify(self, subject, body):
        Ops.mails.append(subject)
        print("NOTIFY(模拟): " + subject)


renew.MAX_ATTEMPTS = 1
rc = renew.run(Ops())
print("EXIT", rc, "通知:", Ops.mails)
PY
    rm -f /tmp/zc_drill_renew_state.json
    unblock
    trap cleanup EXIT
    echo "-- 删掉规则之后再查一次(应当: 都通)"
    sleep 15     # 演练期间小程序的登录请求可能还挂着, 规则删掉后它会重试成功(2026-11-30: 删规则后 3 秒换到了新令牌); 等它落定再核对
    runuser -u mitm -- /usr/bin/python3 /opt/mitm/netcheck.py
    echo "   代理程序: $(systemctl is-active evcharge-mitm); 令牌记录: $(python3 -c "import json,time; d=json.load(open('/opt/mitm/data/last_token.json')); print('%d 秒前换的, 可用=%s' % (int(time.time()-d['ts']/1000), d.get('probe_code') == '00'))")"
    python3 /opt/mitm/verify_capture.py | sed 's/^/   /'
fi
echo "=== 结束 $(date -u +%T) UTC"
