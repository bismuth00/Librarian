// 端末のカメラの映像を PC に送り、読み取った ISBN を、開いているタブに入力する。
// Flet の画面は 1 枚の絵として描かれるので、その上に重ねて表示する。
(() => {
  const ASPECT = 4 / 3;
  const SEND_WIDTH = 960; // 送る画像の幅の上限
  const INTERVAL = 200; // 送る間隔の下限(ミリ秒)
  const IDLE = 3 * 60 * 1000; // 何も読み取らないまま過ぎたら、通信量を抑えるために止める
  const GUIDE = "バーコードか ISBN を映してください";

  // ホーム画面から開いたページは、アプリを切り替えても読み込み直されず、古いまま使い続けられる。
  // PC のアプリが新しくなっていたら読み込み直す
  const version = new URL(document.currentScript.src).searchParams.get("v");
  async function checkVersion() {
    if (document.hidden) return;
    try {
      const response = await fetch("version", { cache: "no-store" });
      const latest = response.status === 401 ? "login" : response.ok ? await response.text() : version;
      // 読み込み直しても変わらないときに、繰り返さないようにする
      if (latest === version || sessionStorage.getItem("reloaded_for") === latest) return;
      sessionStorage.setItem("reloaded_for", latest);
      location.reload();
    } catch (e) {
      // つながらないときは、次に確かめる
    }
  }
  document.addEventListener("visibilitychange", checkVersion);
  setInterval(checkVersion, 60 * 1000);

  const style = document.createElement("style");
  style.textContent = `
    #scan-button { position: fixed; z-index: 10; top: calc(10px + env(safe-area-inset-top)); right: 8px; height: 36px; padding: 0 14px;
      border: 1px solid #73777f; border-radius: 18px; background: #f8f9ff; color: #36618e;
      font: 14px sans-serif; cursor: pointer; }
    #scan-button[aria-pressed="true"] { background: #36618e; color: #fff; border-color: #36618e; }
    #scan-panel { position: fixed; z-index: 10; right: 8px; bottom: calc(8px + env(safe-area-inset-bottom)); --small: min(160px, 34vw); width: var(--small);
      border-radius: 8px; overflow: hidden; background: #e1e2e8; color: #191c20;
      box-shadow: 0 2px 12px #0008; font: 13px sans-serif; }
    #scan-panel.large { width: min(320px, 65vw); }
    #scan-panel[hidden] { display: none; }
    #scan-view { position: relative; display: block; width: 100%; padding: 0; border: 0; cursor: pointer; aspect-ratio: ${ASPECT}; background: #000; }
    /* iPhone は、つけ直したときや大きさを変えたときに、映像を枠に合わせず縦長に出すことがある。
       video は透明にして同じ大きさのまま映し続け、見せる映像は canvas に自分で描く。
       display: none にすると、読み取りが止まるおそれがある */
    #scan-view video { position: absolute; top: 0; left: 0; width: var(--small); height: calc(var(--small) / (${ASPECT})); opacity: 0.01; }
    #scan-view canvas { position: absolute; top: 0; left: 0; width: 100%; height: 100%; }
    #scan-view.read { outline: 4px solid #4caf50; outline-offset: -4px; }
    #scan-size { position: absolute; top: 4px; right: 4px; width: 24px; height: 24px; padding: 4px;
      box-sizing: border-box; border-radius: 4px; background: #0008; stroke: #fff; stroke-width: 2; fill: none; }
    #scan-status { padding: 6px 4px; line-height: 1.3; font-size: 12px; text-align: center; }
    #scan-panel.large #scan-status { padding: 8px 12px; font-size: 13px; line-height: 17px; text-align: left; }
    #scan-panel.large #scan-status.guide { font-size: 12px; }
    #scan-panel.small #scan-status.guide { display: none; }
    #scan-panel.none { width: 152px; }
    #scan-panel.none #scan-view { position: absolute; inset: 0; aspect-ratio: auto; background: none; }
    #scan-panel.none #scan-view canvas { display: none; }
    #scan-panel.none #scan-size { top: 50%; transform: translateY(-50%); background: none; stroke: #43474e; }
    #scan-panel.none #scan-status { padding: 10px 30px 10px 10px; text-align: left; }
  `;
  document.head.append(style);

  const button = document.createElement("button");
  button.id = "scan-button";
  button.type = "button";
  button.textContent = "カメラ";
  button.setAttribute("aria-pressed", "false");
  const panel = document.createElement("div");
  panel.id = "scan-panel";
  panel.hidden = true;
  const view = document.createElement("button");
  view.id = "scan-view";
  view.type = "button";
  const video = document.createElement("video");
  video.muted = true;
  video.playsInline = true; // iPhone で全画面にならないようにする
  const status = document.createElement("div");
  status.id = "scan-status";
  status.setAttribute("role", "status");
  const preview = document.createElement("canvas");
  view.append(video, preview);
  view.insertAdjacentHTML("beforeend", '<svg id="scan-size" viewBox="0 0 16 16"><path/></svg>');

  // 押すたびに、この順に切り替える。読み取る範囲は変わらない
  const EXPAND = "M9 7l5-5M10 2h4v4M7 9l-5 5M2 10v4h4";
  const SIZES = [
    { name: "small", label: "映像を大きくする", icon: EXPAND },
    { name: "large", label: "映像を隠す", icon: "M3 13h10" },
    { name: "none", label: "映像を表示する", icon: EXPAND },
  ];
  let size = Math.max(0, SIZES.findIndex((s) => s.name === localStorage.getItem("camera_size")));
  let message = "";
  let guide = false;

  function update() {
    const { name, label, icon } = SIZES[size];
    panel.className = name;
    view.setAttribute("aria-label", label);
    view.querySelector("path").setAttribute("d", icon);
    // 映像がないときは、映し方の案内の代わりに、動いていることだけを知らせる
    status.textContent = guide && name === "none" ? "読み取り中" : message;
    status.classList.toggle("guide", guide);
  }
  view.addEventListener("click", () => {
    size = (size + 1) % SIZES.length;
    localStorage.setItem("camera_size", SIZES[size].name);
    update();
  });

  // 小さいときは、映し方の案内を省いて、一覧を隠さないようにする
  function show(text, isGuide = false) {
    message = text;
    guide = isGuide;
    update();
    button.textContent = "カメラ";
    panel.hidden = false;
    panel.style.visibility = "visible";
  }

  // 映像が出て、PC から最初の返事が来るまでは、大きさや文字が変わるのを見せない。
  // iPhone で映像が始まらなくなるおそれがあるので、場所は取ったまま見えなくする
  function prepare() {
    button.textContent = "準備中";
    panel.hidden = false;
    panel.style.visibility = "hidden";
  }
  update();
  panel.append(view, status);
  document.body.append(button, panel);

  const canvas = document.createElement("canvas");
  let run = 0; // つけ直すたびに増やし、前の処理を終わらせる
  let on = false;
  let stream = null;
  let audio = null;

  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  function beep() {
    if (navigator.vibrate) navigator.vibrate(80);
    if (!audio) return;
    const tone = audio.createOscillator();
    const gain = audio.createGain();
    tone.frequency.value = 1200;
    gain.gain.value = 0.2;
    tone.connect(gain).connect(audio.destination);
    tone.start();
    tone.stop(audio.currentTime + 0.12);
    view.classList.add("read");
    setTimeout(() => view.classList.remove("read"), 600);
  }

  // 映像の中央を、枠と同じ縦横の比で切り出して target に描く。幅は width までにする
  function draw(target, width) {
    const w = video.videoWidth;
    const h = video.videoHeight;
    const cropped = Math.min(w, h * ASPECT);
    const scale = Math.min(1, width / cropped);
    const size = [Math.round(cropped * scale), Math.round((cropped / ASPECT) * scale)];
    // 同じ値でも、入れると描いたものが消えてちらつく
    if (target.width !== size[0]) target.width = size[0];
    if (target.height !== size[1]) target.height = size[1];
    target.getContext("2d").drawImage(
      video, (w - cropped) / 2, (h - cropped / ASPECT) / 2, cropped, cropped / ASPECT, 0, 0, ...size);
  }

  // カメラがついている間、見せる映像を描き続ける
  function drawPreview(id) {
    if (run !== id) return;
    if (video.videoWidth && preview.clientWidth) {
      draw(preview, preview.clientWidth * devicePixelRatio);
    }
    requestAnimationFrame(() => drawPreview(id));
  }

  // 画面に見えている範囲だけを JPEG にする
  function capture() {
    draw(canvas, SEND_WIDTH);
    return new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.7));
  }

  async function send(image) {
    const session = sessionStorage.getItem("_flet_session_id") || "";
    const response = await fetch("camera?session=" + encodeURIComponent(session), {
      method: "POST",
      body: image,
      signal: AbortSignal.timeout(10000),
    });
    if (response.status === 401) throw new Error("ページを読み込み直して、暗証番号を入れてください");
    if (!response.ok) throw new Error("PC の準備ができるのを待っています");
    return response.json();
  }

  async function loop(id) {
    let count = null;
    let active = Date.now();
    while (run === id) {
      const started = Date.now();
      if (started - active > IDLE) {
        stop();
        show("3分間読み取りがなかったので、カメラを止めました");
        return;
      }
      if (video.videoWidth) {
        try {
          const image = await capture();
          const result = await send(image);
          if (run !== id) return;
          if (count !== null && result.count > count) {
            active = Date.now();
            beep();
          }
          count = result.count;
          show(result.status || GUIDE, !result.status);
        } catch (e) {
          if (run !== id) return;
          // fetch のエラーは英語なので、そのまま出さない
          show(e.constructor === Error ? e.message : "PC とつながりません");
          await wait(1000);
        }
      }
      await wait(Math.max(0, INTERVAL - (Date.now() - started)));
    }
  }

  function release() {
    run += 1;
    if (stream) stream.getTracks().forEach((track) => track.stop());
    stream = null;
    video.srcObject = null;
    preview.width = 0; // 前の映像を消す
  }

  async function open() {
    release();
    const id = run;
    prepare();
    if (!navigator.mediaDevices) {
      show("カメラを使うには、https:// で始まるアドレスで開いてください");
      return;
    }
    let opened;
    try {
      opened = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: {
          facingMode: { ideal: "environment" },
          width: { ideal: 1920 },
          height: { ideal: 1080 },
          advanced: [{ focusMode: "continuous" }],
        },
      });
    } catch (e) {
      if (run !== id) return;
      show(e.name === "NotAllowedError" ? "カメラが許可されていません。ブラウザの設定で、このページのカメラを許可してください" : "カメラを開けません。ほかのアプリで使っていないか確認してください");
      return;
    }
    // 準備している間に止められたとき
    if (run !== id) {
      opened.getTracks().forEach((track) => track.stop());
      return;
    }
    stream = opened;
    video.srcObject = stream;
    video.play().catch(() => {});
    drawPreview(id);
    loop(id);
  }

  function stop() {
    on = false;
    button.setAttribute("aria-pressed", "false");
    button.textContent = "カメラ";
    panel.hidden = true;
    release();
  }

  button.addEventListener("click", () => {
    if (on) {
      stop();
      return;
    }
    on = true;
    button.setAttribute("aria-pressed", "true");
    // 音は、ボタンを押したときに準備しないと鳴らせない
    audio = audio || new (window.AudioContext || window.webkitAudioContext)();
    audio.resume();
    open();
  });

  // ほかのアプリに切り替えている間は止め、戻ったらつけ直す
  document.addEventListener("visibilitychange", () => {
    if (!on) return;
    if (document.hidden) release();
    else open();
  });
})();
