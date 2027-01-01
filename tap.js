// ページを開く操作とコピーを、iPhone の Safari でもできるようにする。
// Safari は、押した直後の処理の中でしか、どちらも許さない。Flet は、押したことを PC に送り、
// 返事を受け取ってから行うので、断られる。断られたときは、もう一度押すためのボタンを出す。
(() => {
  const SHOW = 1500; // 「コピーしました」を出しておく時間(ミリ秒)

  const style = document.createElement("style");
  style.textContent = `
    #tap-bar { display: block; width: calc(100% - 16px); position: fixed; z-index: 20; left: 8px; right: 8px; bottom: calc(8px + env(safe-area-inset-bottom));
      max-width: 480px; margin: 0 auto; box-sizing: border-box; padding: 0 16px; border: 0; border-radius: 8px;
      background: #36618e; color: #fff; box-shadow: 0 2px 12px #0008; font: 16px/52px sans-serif; text-align: center;
      text-decoration: none; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; cursor: pointer; }
    #tap-bar.done { background: #2e3036; pointer-events: none; }
  `;
  document.head.append(style);

  let bar = null;

  function hide() {
    if (bar) bar.remove();
    bar = null;
  }

  function show(tag, text) {
    hide();
    bar = document.createElement(tag);
    bar.id = "tap-bar";
    bar.textContent = text;
    document.body.append(bar);
    return bar;
  }

  // ほかの場所を押したら、やめたとみなす
  document.addEventListener("pointerdown", (e) => {
    if (bar && !bar.contains(e.target)) hide();
  }, true);

  const open = window.open.bind(window);
  window.open = (url, target, features) => {
    if (target === "_self" || target === "_top") return open(url, target, features);
    // noopener を付けると、開けたかどうかが分からない。代わりに、開いたページからの参照を切る
    const opened = open(url, target || "_blank");
    if (opened) {
      opened.opener = null;
      return opened;
    }
    const { hostname, searchParams } = new URL(url, location.href);
    const word = hostname === "www.google.com" && searchParams.get("q");
    const link = show("a", word ? `「${word}」を検索` : "ページを開く");
    link.href = url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    // 先に消すと、リンクが働かない
    link.addEventListener("click", () => setTimeout(hide));
    return null;
  };

  // https でないページでは使えない
  if (!navigator.clipboard) return;
  const write = navigator.clipboard.writeText.bind(navigator.clipboard);

  function done() {
    const shown = show("div", "コピーしました");
    shown.classList.add("done");
    shown.setAttribute("role", "status");
    setTimeout(() => {
      if (bar === shown) hide();
    }, SHOW);
  }

  navigator.clipboard.writeText = async (text) => {
    try {
      await write(text);
      done();
    } catch (e) {
      const button = show("button", "ここを押してコピー");
      button.addEventListener("click", () => {
        write(text).then(done, () => show("div", "コピーできませんでした"));
      });
    }
  };
})();
