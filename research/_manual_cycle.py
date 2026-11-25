"""手动触发一轮状态机(测试用): 直接调 run_cycle, 不碰 single_instance/主循环。"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import token_pusher as tp  # noqa: E402

print(f'[{time.strftime("%H:%M:%S")}] 手动触发一轮状态机', flush=True)
ok, reason = tp.run_cycle()
print(f'[{time.strftime("%H:%M:%S")}] 结果: {ok} {reason}', flush=True)
