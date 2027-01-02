"""--web で動かしている間に main が新しくなったら、アプリを自動で起動し直す

アプリは子のプロセスで動かし、親は、終わった子が起動し直しを求めていれば、もう一度起動する。
同じプロセスのままでは、読み込み済みの古いプログラムが残るため。
"""

import os
import signal
import subprocess
import sys
import time

CHILD = "LIBRARIAN_WEB_CHILD"  # 子のプロセスに付ける環境変数
RESTART_CODE = 75  # 起動し直しを求めるときの終了コード
RETRY_SECONDS = 10
GIT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".git")
BRANCH = "refs/heads/main"


def read_version():
    """main の最新のコミットを返す。main 以外のブランチにいるなど、分からなければ None を返す"""
    try:
        with open(os.path.join(GIT_DIR, "HEAD"), encoding="utf-8") as f:
            if f.read().strip() != "ref: " + BRANCH:
                return None
        with open(os.path.join(GIT_DIR, *BRANCH.split("/")), encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None


def supervise():
    """親なら、子が終わるまで待って、そのままアプリを終わらせる。子なら何もせずに戻る"""
    if os.environ.get(CHILD):
        return
    command = [sys.executable, *sys.argv]
    environment = {**os.environ, CHILD: "1"}
    restarted = False
    while True:
        # Ctrl+C は子にも届く。親は、子が片付けを終えるのを待つ
        signal.signal(signal.SIGINT, lambda *_: None)
        code = subprocess.call(command, env=environment)
        if code == RESTART_CODE:
            restarted = True
            continue
        # 終わるときは 0 になる。初めての起動での失敗は、直してもらう必要がある
        if code == 0 or not restarted:
            sys.exit(code)
        # 外出先では起動し直せない。前の通信の後始末や、部品の追加が終わるのを待ってやり直す
        print("起動できませんでした。{}秒後にやり直します".format(RETRY_SECONDS), flush=True)
        signal.signal(signal.SIGINT, signal.default_int_handler)
        try:
            time.sleep(RETRY_SECONDS)
        except KeyboardInterrupt:
            sys.exit(0)


class Watcher:
    """main が起動したときから変わったかどうかを調べる"""

    def __init__(self):
        self.version = read_version()
        self.waiting = False

    def is_outdated(self):
        version = read_version()
        if self.version is None:
            self.version = version
        return version not in (None, self.version)

    def notify_waiting(self):
        """入力の途中で待つことを、1 回だけ知らせる"""
        if not self.waiting:
            self.waiting = True
            print("アプリが新しくなりました。入力や処理が終わったら、起動し直します", flush=True)
