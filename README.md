# Librarian

私物の漫画(ブクログ)と会社資料を管理するアプリです。Windows で動かします。

## 準備

Python 3.13 と Google Chrome が必要です。カメラで ISBN の数字を読み取るときは、Tesseract も入れてください。

```powershell
git clone https://github.com/bismuth00/Librarian.git
cd Librarian
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

次のファイルは git に入れていません。使っている PC から、USB メモリなどで同じフォルダーにコピーしてください。
パスワードや鍵が入っているので、メールやチャットでは送らないでください。

| ファイル | 内容 |
| --- | --- |
| config.json | ブクログのユーザー名とパスワード |
| books.json | 会社資料のデータ |
| firebase.json | Firestore につなぐ鍵 |

```powershell
.venv\Scripts\python.exe librarian.py
```

漫画のデータや本棚などのキャッシュは、使うときに自動で作られます。

## PC の間で共有するデータ

シリーズの状態と既刊の変更、手で加えた巻は、Firestore に保存して PC の間で共有します。

- 別の PC で変えた内容は、次に起動したときか、手入力のデータを変えたときに反映されます。
- 初めてつないだ PC にもとからあった内容は、Firestore に加えます。同じシリーズや巻が両方にあれば、Firestore の内容を使います。
- インターネットにつながらないときは、前に読み込んだ内容を表示します。変えることはできません。
- シリーズの状態、既刊の巻数、書名から分からない本の巻を調べた結果も共有します。つながらないときは PC に保存し、次につながったときに合わせます。両方の PC にあれば、調べた日時の新しいほうを使います。
- firebase.json がなければ、その PC の中だけに保存します。
