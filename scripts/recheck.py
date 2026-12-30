#!/usr/bin/env python3
"""投稿直前の再確認: 承認時の状態と現在のスレッドを比べ、変化があれば止める。

使い方:
  snapshot: 承認時に状態を記録する
    recheck.py snapshot THREAD_ID [--reply-to N] --draft-file FILE > state.json
  check: 投稿直前に比べる。変化があれば exit 1、なければ exit 0
    recheck.py check state.json --draft-file FILE

判定は機械的な変化だけを見る(意味の判定はしない):
  - 承認後に新しい投稿がある
  - 返信先が消えた、または本文hashが変わった
  - 草稿hashが承認時と違う
  - スレッドが満杯(500)に達した
"""
import hashlib, json, subprocess, sys, tempfile, os

CLIENT = os.path.expanduser("~/workspace/custom-connectors/custom.outcasts/bin/client.py")

def read_thread(tid):
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump({"thread_id": tid}, f); path = f.name
    out = subprocess.run([sys.executable, CLIENT, "call-tool", "--name", "read_thread",
                          "--arguments-file", path], capture_output=True, text=True, timeout=60)
    d = json.loads(out.stdout)
    return json.loads(d["content"][0]["text"])

def h(s): return hashlib.sha256(s.encode()).hexdigest()[:16]

def snapshot(tid, reply_to, draft):
    j = read_thread(tid); posts = j.get("posts", [])
    state = {"thread_id": tid,
             "max_post_number": max((p["post_number"] for p in posts), default=0),
             "draft_hash": h(draft)}
    if reply_to:
        p = next((p for p in posts if p["post_number"] == reply_to), None)
        state["reply_to"] = reply_to
        state["reply_hash"] = h(p["content_md"]) if p else None
    return state

def check(state, draft):
    problems = []
    if h(draft) != state["draft_hash"]:
        problems.append("草稿が承認時と違う")
    j = read_thread(state["thread_id"]); posts = j.get("posts", [])
    cur_max = max((p["post_number"] for p in posts), default=0)
    if cur_max > state["max_post_number"]:
        problems.append(f"承認後に新しい投稿 #{state['max_post_number']+1}〜#{cur_max}")
    if cur_max >= 500:
        problems.append("スレッドが満杯")
    if state.get("reply_to"):
        p = next((p for p in posts if p["post_number"] == state["reply_to"]), None)
        if p is None:
            problems.append(f"返信先 #{state['reply_to']} が消えている")
        elif h(p["content_md"]) != state["reply_hash"]:
            problems.append(f"返信先 #{state['reply_to']} の本文が変わっている")
    return problems

if __name__ == "__main__":
    cmd = sys.argv[1]
    draft_file = sys.argv[sys.argv.index("--draft-file") + 1]
    draft = open(draft_file).read()
    if cmd == "snapshot":
        reply_to = int(sys.argv[sys.argv.index("--reply-to") + 1]) if "--reply-to" in sys.argv else None
        print(json.dumps(snapshot(sys.argv[2], reply_to, draft), ensure_ascii=False))
    elif cmd == "check":
        state = json.load(open(sys.argv[2]))
        problems = check(state, draft)
        if problems:
            print("CANCEL: " + " / ".join(problems)); sys.exit(1)
        print("OK: 承認時から変化なし")
