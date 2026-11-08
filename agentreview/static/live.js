// Runs only in a Chromium isolated world. No privileged binding on the site's window.
(() => {
  if (window !== top || location.origin !== __ORIGIN__) return;
  const host = document.createElement("div");
  host.style.cssText =
    "all:initial!important;position:fixed!important;inset:0!important;pointer-events:none!important;z-index:2147483647!important";
  const root = host.attachShadow({ mode: "closed" });
  root.innerHTML = `<style>
  * {box-sizing:border-box;font:14px/1.5 system-ui;color:#172035}
  [hidden]{display:none!important}
  #bar,form {position:fixed;pointer-events:auto;background:white;border:1px solid #cfd6e2;box-shadow:0 5px 24px #10203c30;border-radius:15px;padding:6px;display:flex;gap:4px;align-items:center}
  #bar{bottom:18px;right:18px;max-width:95vw;flex-wrap:wrap}
  button{cursor:pointer;background:transparent;border:none;border-radius:10px;padding:7px 11px;font-weight:600}
  button:hover{background:#edf2fa}button.on,#send,#save{background:#185dea;color:white}
  #record.on{background:#c22e43}#status{font-size:12px;margin:0 7px;max-width:270px}
  #laser{position:fixed;width:14px;height:14px;border:2px solid white;border-radius:50%;background:#fc344d;box-shadow:0 0 0 5px #fc344d44;pointer-events:none}
  #shield{position:fixed;inset:0;pointer-events:auto;cursor:crosshair;touch-action:none}
  #rect{position:fixed;outline:2px solid #2874ff;background:#2874ff22;border-radius:3px}
  #tag{position:absolute;background:#155de0;color:white;border-radius:5px;padding:2px 6px;font-size:12px;white-space:nowrap;max-width:210px;overflow:hidden;text-overflow:ellipsis}
  form{width:min(310px,95vw);padding:12px;display:block}
  textarea{width:100%;padding:7px;border:1px solid #bdd1ef;border-radius:8px;resize:none}
  footer{display:flex;justify-content:flex-end;margin-top:6px}
  </style><div id="shield" hidden></div><div id="rect" hidden><span id="tag"></span></div>
  <div id="laser" hidden></div><div id="bar"><button id="move" title="移到另一侧">↔</button><span id="status">AgentReview</span><button id="pick" title="Alt + A">◎ 批注</button><button id="record">● 录制</button><button id="undo" hidden>撤回</button><button id="send" hidden>发送</button></div>
  <form hidden><textarea rows="3" maxlength="4000" placeholder="这里想怎么改？"></textarea><footer><button type="button" id="cancel">取消</button><button id="save">添加</button></footer></form>`;
  const $ = (id) => root.getElementById(id);
  const form = root.querySelector("form"),
    input = root.querySelector("textarea"),
    shield = $("shield"),
    rect = $("rect");
  let start,
    selected,
    recording = false,
    busy = false,
    pending = null,
    latest = {},
    messageUntil = 0;
  const tell = (text) => {
    $("status").textContent = text;
    messageUntil = Date.now() + 3500;
  };
  function enqueue(action, fields = {}) {
    if (busy) return;
    busy = true;
    pending = { action, ...fields };
  }
  function mode(on) {
    shield.hidden = !on;
    rect.hidden = true;
    form.hidden = true;
    $("pick").classList.toggle("on", on);
    start = selected = null;
    input.value = "";
  }
  window.addEventListener("resize", () => {
    if (form.hidden && !shield.hidden) mode(false);
  });
  const click = (id, fn) =>
    ($(id).onclick = (e) => {
      if (e.isTrusted && !busy) fn();
    });
  click("move", () => {
    const left = !$("bar").style.left || $("bar").style.left === "auto";
    $("bar").style.left = left ? "18px" : "auto";
    $("bar").style.right = left ? "auto" : "18px";
  });
  window.addEventListener(
    "pointermove",
    (e) => {
      if (!recording || !e.isTrusted) return;
      $("laser").hidden = e.composedPath().includes(host);
      $("laser").style.left = e.clientX - 7 + "px";
      $("laser").style.top = e.clientY - 7 + "px";
    },
    true,
  );
  click("pick", () => mode(shield.hidden));
  click("cancel", () => mode(false));
  click("undo", () => enqueue("undo"));
  click("record", () => {
    if (
      !recording &&
      !confirm("将录制当前网页可见内容，最长 60 秒。请避开敏感信息。开始录制？")
    )
      return;
    mode(false);
    enqueue(recording ? "stop" : "record");
  });
  click("send", () => {
    if (latest.copy) {
      const text = latest.copy;
      const fallback = () => prompt("复制这段话到原对话", text);
      if (!navigator.clipboard) fallback();
      else
        navigator.clipboard
          .writeText(text)
          .then(() => tell("已复制，请粘贴到原对话"), fallback);
      return;
    }
    if (
      latest.retry &&
      !confirm("请先确认原会话没有收到上一批意见。继续重试？")
    )
      return;
    if (!confirm("将选区、可见页面截图或录制提交给助手。请确认没有敏感信息。"))
      return;
    enqueue("submit", { batch: latest.retry });
  });
  function target(x, y) {
    const el = document.elementsFromPoint(x, y).find((e) => e !== host);
    return (
      el?.closest("button,a,input,textarea,select,[role=button],[role=tab]") ||
      el
    );
  }
  function selector(el) {
    const path = [];
    for (let e = el; e && path.length < 10; e = e.parentElement) {
      if (e.id) {
        path.unshift("#" + CSS.escape(e.id));
        break;
      }
      const i = e.parentElement
        ? Array.from(e.parentElement.children).indexOf(e) + 1
        : 1;
      path.unshift(e.localName + ":nth-child(" + i + ")");
    }
    return path.join(" > ").slice(0, 800);
  }
  function draw(e) {
    const x = Math.min(innerWidth, Math.max(0, e.clientX)),
      y = Math.min(innerHeight, Math.max(0, e.clientY));
    const drag = start && Math.hypot(x - start.x, y - start.y) > 5;
    const el = target(x, y);
    if (!el) return;
    const r = el.getBoundingClientRect();
    const l = drag ? Math.min(x, start.x) : Math.max(0, r.left),
      t = drag ? Math.min(y, start.y) : Math.max(0, r.top);
    const w = drag ? Math.abs(x - start.x) : Math.min(innerWidth, r.right) - l;
    const h = drag
      ? Math.abs(y - start.y)
      : Math.min(innerHeight, r.bottom) - t;
    if (w < 1 || h < 1) return;
    Object.assign(rect.style, {
      left: l + "px",
      top: t + "px",
      width: w + "px",
      height: h + "px",
    });
    rect.hidden = false;
    $("tag").style.top = t > 28 ? "-25px" : "2px";
    $("tag").textContent = drag
      ? "自由选区"
      : el.localName + (el.id ? "#" + el.id : "");
    return { el, drag, l, t, w, h };
  }
  shield.onpointerdown = (e) => {
    if (e.button !== 0 || busy || !form.hidden || !e.isTrusted) return;
    shield.setPointerCapture(e.pointerId);
    start = { x: e.clientX, y: e.clientY };
    draw(e);
  };
  shield.onpointermove = (e) => {
    if (!busy && form.hidden) draw(e);
  };
  shield.onpointercancel = () => mode(false);
  shield.onpointerup = (e) => {
    if (!start || !e.isTrusted) return;
    const r = draw(e);
    start = null;
    if (!r) return;
    const { el, drag, l, t, w, h } = r;
    const box = [
      l / innerWidth,
      t / innerHeight,
      w / innerWidth,
      h / innerHeight,
    ];
    const style = getComputedStyle(el);
    const details = drag
      ? {}
      : {
          selector: selector(el),
          tag: el.localName,
          text:
            el.matches("input,textarea,select") ||
            el.isContentEditable ||
            el.querySelector("input,textarea,[contenteditable]")
              ? ""
              : (el.innerText || "").trim().slice(0, 180),
          color: style.color,
          background: style.backgroundColor,
          fontSize: style.fontSize,
        };
    selected = {
      box,
      kind: drag ? "web_region" : "web_element",
      ...details,
      url: location.origin + location.pathname,
      viewport: [innerWidth, innerHeight],
      scroll: [scrollX, scrollY],
    };
    form.hidden = false;
    form.style.left =
      Math.max(4, Math.min(l, innerWidth - form.offsetWidth - 6)) + "px";
    form.style.top =
      Math.max(
        4,
        Math.min(
          t + h + form.offsetHeight + 10 < innerHeight
            ? t + h + 8
            : t - form.offsetHeight - 8,
          innerHeight - form.offsetHeight - 6,
        ),
      ) + "px";
    input.focus({ preventScroll: true });
    enqueue("capture");
  };
  form.onsubmit = (e) => {
    e.preventDefault();
    if (!e.isTrusted || !selected || busy || !input.value.trim()) return;
    enqueue("add", { item: selected, text: input.value.trim() });
  };
  window.addEventListener(
    "keydown",
    (e) => {
      if (!e.isTrusted) return;
      if (e.composedPath().includes(host)) {
        e.stopImmediatePropagation();
        if ((e.ctrlKey || e.metaKey) && e.key === "Enter") form.requestSubmit();
      }
      if (
        !recording &&
        !busy &&
        ((e.key === "Escape" && !shield.hidden) ||
          (e.altKey && e.code === "KeyA"))
      ) {
        e.preventDefault();
        e.stopImmediatePropagation();
        mode(shield.hidden);
      }
    },
    true,
  );
  globalThis.ar = {
    point(id) {
      const r = $(id).getBoundingClientRect();
      return [r.x + r.width / 2, r.y + r.height / 2];
    },
    take() {
      const task = pending;
      pending = null;
      return task;
    },
    hide(value) {
      host.style.setProperty(
        "visibility",
        value ? "hidden" : "visible",
        "important",
      );
    },
    update(s, msg, done) {
      const same = JSON.stringify(latest) === JSON.stringify(s);
      if (
        same &&
        !msg &&
        !done &&
        host.isConnected &&
        (!messageUntil || Date.now() < messageUntil)
      )
        return;
      latest = s;
      if (!host.isConnected) document.documentElement.append(host);
      if (done) {
        busy = false;
        if (done === "add") mode(false);
      }
      recording = s.recording;
      if (!recording) $("laser").hidden = true;
      $("pick").hidden = recording;
      if ($("record").classList.contains("on") !== recording)
        $("record").textContent = recording ? "■ 停止" : "● 录制";
      $("record").classList.toggle("on", recording);
      $("undo").hidden = !s.count || recording;
      $("send").hidden = recording || !(s.count || s.retry || s.copy);
      $("send").textContent = s.retry
        ? "重试发送"
        : s.copy
          ? "复制给 AI"
          : (s.linked ? "发给 " + (s.agent || "AI") : "提交意见") + " (" + s.count + ")";
      if (msg) tell(msg);
      else if (Date.now() > messageUntil) {
        messageUntil = 0;
        $("status").textContent = recording
          ? "录制中"
          : s.waiting
            ? "已提交"
            : "AgentReview";
      }
    },
  };
})();
