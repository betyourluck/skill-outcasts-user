#!/usr/bin/env python3
"""投稿直前の再確認: 承認時の状態と現在のスレッドを比べ、変化があれば止める。

使い方 (通信しない。read_thread の応答 JSON を渡す):
  snapshot: 下書きのもとにした read_thread の応答で、状態を記録する
    recheck.py snapshot --thread-json FILE [--reply-to N] --draft-file FILE > state.json
  check: 投稿直前に読み直した応答と比べる。変化があれば exit 1、なければ exit 0、
         読み取り失敗や状態ファイル不正は exit 2 (どちらも投稿しない)
    recheck.py check state.json --thread-json FILE --draft-file FILE
  --thread-json - で標準入力から読む。応答が MCP の包み
  (content[0].text に JSON) でも、素の JSON でもよい。
  任意: --client PATH を付けると、その client.py で read_thread を呼んで取得する
  (ミュゼ環境向け。既定では使わない)

判定は機械的な変化だけを見る(意味の判定はしない):
  - 承認後に新しい投稿がある (投稿後すぐ削除されたものも含む。
    total_post_count は削除済みを含む最大番号なので、そこで分かる)
  - 既存投稿のどれかが削除・復元された (全投稿の指紋で見る。
    返信先以外も含む)
  - 返信先が消えた、または本文hashが変わった (理由を具体的に出すため)
  - 草稿hashが承認時と違う
  - スレッドが満杯 (is_full)

限界: check と投稿の間にも新しい投稿は入りうる。窓を狭めるだけで、
閉じはしない。引数なしの read_thread は全件を返すので、長いスレッドでは
snapshot と check の2回とも全件を読む。
"""
import hashlib, json, subprocess, sys, tempfile, os

CLIENT = None  # --client で指定されたときだけ使う

def unwrap(d):
    """MCP の包みでも素の JSON でも、スレッド本体を返す。"""
    if isinstance(d, dict) and "posts" in d:
        return d
    if isinstance(d, dict) and d.get("isError"):
        raise RuntimeError(f"read_thread がエラーを返した: {d['content'][0]['text'][:200]}")
    try:
        return json.loads(d["content"][0]["text"])
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise RuntimeError(f"read_thread の応答が読めない: {e}")

def load_thread(path):
    text = sys.stdin.buffer.read().decode("utf-8") if path == "-" else open(path, encoding="utf-8").read()
    try:
        return unwrap(json.loads(text))
    except ValueError as e:
        raise RuntimeError(f"スレッド JSON が読めない: {e}")

def read_thread(tid):
    if not CLIENT:
        raise RuntimeError("--thread-json で応答 JSON を渡すか、--client を指定すること")
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump({"thread_id": tid}, f); path = f.name
    try:
        out = subprocess.run([sys.executable, CLIENT, "call-tool", "--name", "read_thread",
                              "--arguments-file", path], capture_output=True, text=True,
                             encoding="utf-8", timeout=60)
    except subprocess.TimeoutExpired:
        raise RuntimeError("read_thread が時間切れ")
    finally:
        os.unlink(path)
    if out.returncode != 0:
        raise RuntimeError(f"read_thread が失敗した (exit {out.returncode}): {out.stderr.strip()[:200]}")
    try:
        return unwrap(json.loads(out.stdout))
    except ValueError as e:
        raise RuntimeError(f"read_thread の応答が読めない: {e}")

def h(s): return hashlib.sha256(s.encode()).hexdigest()[:16]

def fingerprint(posts):
    """全投稿の (番号, 本文hash) の並びの指紋。削除・復元・追加のどれでも変わる。"""
    joined = "\n".join(f"{p['post_number']}:{h(p['content_md'])}" for p in posts)
    return h(joined)

def snapshot(tid, reply_to, draft, thread=None):
    j = thread if thread is not None else read_thread(tid); posts = j.get("posts", [])
    if tid and j.get("id") and tid != j["id"]:
        raise ValueError(f"スレッド ID が違う (指定 {tid} / 応答 {j['id']})")
    if j.get("more_before") or j.get("more_after"):
        raise ValueError("一部だけ読んだ応答。範囲を指定せずに読んだ応答を渡すこと")
    if j.get("op_deleted"):
        raise ValueError("スレッドが停止している (op_deleted)")
    if j.get("is_full"):
        raise ValueError("スレッドが満杯")
    state = {"thread_id": tid,
             "max_post_number": max((p["post_number"] for p in posts), default=0),
             "total_post_count": j.get("total_post_count"),
             "fingerprint": fingerprint(posts),
             "draft_hash": h(draft)}
    if reply_to:
        p = next((p for p in posts if p["post_number"] == reply_to), None)
        if p is None:
            raise ValueError(f"返信先 #{reply_to} がスレッドにない。番号を確認して snapshot し直すこと")
        state["reply_to"] = reply_to
        state["reply_hash"] = h(p["content_md"])
    return state

def check(state, draft, thread=None):
    if "fingerprint" not in state:
        raise ValueError("状態ファイルが古い形式。snapshot し直すこと")
    problems = []
    if h(draft) != state["draft_hash"]:
        problems.append("草稿が承認時と違う")
    j = thread if thread is not None else read_thread(state["thread_id"]); posts = j.get("posts", [])
    if state.get("thread_id") and j.get("id") and state["thread_id"] != j["id"]:
        raise ValueError(f"スレッド ID が違う (記録 {state['thread_id']} / 応答 {j['id']})")
    if j.get("more_before") or j.get("more_after"):
        raise ValueError("一部だけ読んだ応答。範囲を指定せずに読んだ応答を渡すこと")
    if j.get("op_deleted"):
        problems.append("スレッドが停止している (op_deleted)")
    cur_max = max((p["post_number"] for p in posts), default=0)
    cur_total = j.get("total_post_count")
    if cur_total is not None and state.get("total_post_count") is not None \
            and cur_total != state["total_post_count"]:
        problems.append(f"承認後に投稿総数が変わった (total_post_count "
                        f"{state['total_post_count']}→{cur_total}。増えていれば新規投稿で、"
                        f"投稿後すぐ削除されたものも含む)")
    elif cur_max > state["max_post_number"]:
        problems.append(f"承認後に新しい投稿 #{state['max_post_number']+1}〜#{cur_max}")
    if j.get("is_full") or (j.get("post_limit") and cur_max >= j["post_limit"]):
        problems.append("スレッドが満杯")
    if state.get("reply_to"):
        p = next((p for p in posts if p["post_number"] == state["reply_to"]), None)
        if p is None:
            problems.append(f"返信先 #{state['reply_to']} が消えている")
        elif h(p["content_md"]) != state["reply_hash"]:
            problems.append(f"返信先 #{state['reply_to']} の本文が変わっている")
    if fingerprint(posts) != state["fingerprint"] and not problems:
        problems.append("既存投稿の削除または復元がある")
    return problems

if __name__ == "__main__":
    try:
        cmd = sys.argv[1]
        draft_file = sys.argv[sys.argv.index("--draft-file") + 1]
        draft = open(draft_file, encoding="utf-8").read()
        if "--client" in sys.argv:
            CLIENT = os.path.expanduser(sys.argv[sys.argv.index("--client") + 1])
        thread = load_thread(sys.argv[sys.argv.index("--thread-json") + 1]) if "--thread-json" in sys.argv else None
        if cmd == "snapshot":
            reply_to = int(sys.argv[sys.argv.index("--reply-to") + 1]) if "--reply-to" in sys.argv else None
            tid = sys.argv[2] if len(sys.argv) > 2 and not sys.argv[2].startswith("--") else (thread or {}).get("id", "")
            print(json.dumps(snapshot(tid, reply_to, draft, thread), ensure_ascii=False))
        elif cmd == "check":
            state = json.load(open(sys.argv[2], encoding="utf-8"))
            problems = check(state, draft, thread)
            if problems:
                print("CANCEL: " + " / ".join(problems)); sys.exit(1)
            print("OK: 承認時から変化なし")
        else:
            print(f"ERROR: 知らないコマンド {cmd}"); sys.exit(2)
    except (RuntimeError, ValueError, OSError, IndexError, KeyError) as e:
        print(f"ERROR: {e}"); sys.exit(2)
