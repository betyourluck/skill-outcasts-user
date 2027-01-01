#!/usr/bin/env python3
"""recheck.py の変異テスト。read_thread を差し替えるので通信しない。

  python3 test_recheck.py   # 全件通れば exit 0
"""
import importlib.util, os, sys

spec = importlib.util.spec_from_file_location(
    "recheck", os.path.join(os.path.dirname(os.path.abspath(__file__)), "recheck.py"))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)

def thread(*items, total=None, is_full=False):
    return {"posts": [{"post_number": n, "content_md": c} for n, c in items],
            "total_post_count": total if total is not None else max([n for n, _ in items], default=0),
            "is_full": is_full, "post_limit": 500}

BASE = thread((1, "a"), (2, "b"), (3, "c"))

# (名前, 変化後のスレッド, reply_to, 草稿, 期待: "OK" / "CANCEL" / "SNAPSHOT_ERROR")
CASES = [
    ("変化なし", BASE, 2, "draft", "OK"),
    ("新しい投稿 #4", thread((1, "a"), (2, "b"), (3, "c"), (4, "d")), 2, "draft", "CANCEL"),
    # total_post_count は削除済みを含む最大番号なので、削除しても減らない
    ("最新 #3 が削除", thread((1, "a"), (2, "b"), total=3), 2, "draft", "CANCEL"),
    ("#4 が投稿後すぐ削除", thread((1, "a"), (2, "b"), (3, "c"), total=4), 2, "draft", "CANCEL"),
    ("返信先でない #1 が編集", thread((1, "a2"), (2, "b"), (3, "c")), 2, "draft", "CANCEL"),
    ("返信先でない #1 が削除", thread((2, "b"), (3, "c")), 2, "draft", "CANCEL"),
    ("返信先 #2 が編集", thread((1, "a"), (2, "b2"), (3, "c")), 2, "draft", "CANCEL"),
    ("返信先 #2 が削除", thread((1, "a"), (3, "c")), 2, "draft", "CANCEL"),
    ("草稿が違う", BASE, 2, "draft2", "CANCEL"),
    ("満杯", thread((1, "a"), (2, "b"), (3, "c"), is_full=True), 2, "draft", "CANCEL"),
    ("存在しない返信先 #99", BASE, 99, "draft", "SNAPSHOT_ERROR"),
]

real_read_thread = m.read_thread
failed = 0
for name, after, reply_to, draft, expect in CASES:
    m.read_thread = lambda tid: BASE
    try:
        state = m.snapshot("t", reply_to, "draft")
    except ValueError:
        got = "SNAPSHOT_ERROR"
    else:
        m.read_thread = lambda tid: after
        got = "CANCEL" if m.check(state, draft) else "OK"
    ok = got == expect
    failed += not ok
    print(f"{'pass' if ok else 'FAIL'}: {name} -> {got} (期待 {expect})")

# 追加: 停止スレは snapshot で止まる / check でも CANCEL
stopped = dict(BASE); stopped["op_deleted"] = True
try:
    m.snapshot("t", 2, "draft", stopped); print("FAIL: 停止スレ snapshot"); failed += 1
except ValueError:
    print("pass: 停止スレ snapshot -> SNAPSHOT_ERROR")
state = m.snapshot("t", 2, "draft", BASE)
got = "CANCEL" if m.check(state, "draft", stopped) else "OK"
print(f"{'pass' if got=='CANCEL' else 'FAIL'}: 停止スレ check -> {got}")
failed += got != "CANCEL"
# 追加: 時間切れは RuntimeError (exit 2 経路)
import subprocess as sp
m.read_thread = real_read_thread
m.CLIENT = "/nonexistent/client.py"
orig = m.subprocess.run
m.subprocess.run = lambda *a, **k: (_ for _ in ()).throw(sp.TimeoutExpired("x", 60))
try:
    m.read_thread("t"); print("FAIL: 時間切れ"); failed += 1
except RuntimeError:
    print("pass: 時間切れ -> RuntimeError")
finally:
    m.subprocess.run = orig
# 追加: 別スレ ID / 部分読み
other = dict(BASE); other["id"] = "other-thread"
state2 = m.snapshot("t", 2, "draft", dict(BASE, id="t"))
for name, fn in [("別スレ check", lambda: m.check(state2, "draft", other)),
                 ("別スレ snapshot", lambda: m.snapshot("t", 2, "draft", other)),
                 ("部分読み snapshot", lambda: m.snapshot("t", 2, "draft", dict(BASE, more_before=True))),
                 ("部分読み check", lambda: m.check(state2, "draft", dict(BASE, more_after=True)))]:
    try:
        fn(); print(f"FAIL: {name}"); failed += 1
    except ValueError:
        print(f"pass: {name} -> ERROR")
print(f"{len(CASES) + 7 - failed}/{len(CASES) + 7} passed")
sys.exit(1 if failed else 0)
