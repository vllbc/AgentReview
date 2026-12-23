// Runs only in a Chromium isolated world. No privileged binding on the site's window.
(() => {
  if (window !== top || location.origin !== __ORIGIN__) return;
  const host = document.createElement("div");
  host.style.cssText =
    "all:initial!important;position:fixed!important;inset:0!important;pointer-events:none!important;z-index:2147483647!important";
  const root = host.attachShadow({ mode: "closed" });
  root.innerHTML = `<style>
  * {box-sizing:border-box;font:13px/1.45 -apple-system,BlinkMacSystemFont,"PingFang SC","Segoe UI",system-ui,sans-serif;color:#111827}
  [hidden]{display:none!important}
  button:focus-visible,textarea:focus-visible{outline:3px solid #60a5fa;outline-offset:2px}
  @media (prefers-reduced-motion:reduce) { * {animation:none!important;transition:none!important} }
  #bar {position:fixed;bottom:18px;right:18px;max-width:95vw;pointer-events:auto;background:#18181b;border:1px solid rgba(255,255,255,0.14);box-shadow:0 12px 32px rgba(0,0,0,0.28),0 2px 6px rgba(0,0,0,0.16);border-radius:999px;padding:5px 7px;display:flex;gap:4px;align-items:center;flex-wrap:wrap}
  #bar button{cursor:pointer;background:transparent;border:none;border-radius:999px;padding:6px 11px;font-weight:600;font-size:12.5px;color:#e4e4e7;display:inline-flex;align-items:center;gap:5px;white-space:nowrap}
  #bar button:hover{background:rgba(255,255,255,0.11);color:#ffffff}
  #bar button.on,#send{background:#2563eb;color:#ffffff}
  #bar button.on:hover,#send:hover{background:#1d4ed8}
  #bar #move{padding:6px 8px;color:#a1a1aa}
  #bar #record.on{background:#dc2626;color:#ffffff}
  #bar #record.on:hover{background:#b91c1c}
  #status{font-size:12px;font-weight:600;color:#d4d4d8;margin:0 8px 0 4px;max-width:240px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  #laser{position:fixed;width:14px;height:14px;border:2px solid #ffffff;border-radius:50%;background:#ef4444;box-shadow:0 0 0 5px rgba(239,68,68,0.28);pointer-events:none}
  #shield{position:fixed;inset:0;pointer-events:auto;cursor:crosshair;touch-action:none}
  #rect{position:fixed;outline:2px solid #2563eb;outline-offset:-1px;background:rgba(37,99,235,0.12);border-radius:4px;box-shadow:0 0 0 1px rgba(255,255,255,0.65) inset}
  #tag{position:absolute;left:0;background:#18181b;color:#ffffff;border-radius:6px;padding:2px 7px;font-size:11.5px;font-weight:600;white-space:nowrap;max-width:240px;overflow:hidden;text-overflow:ellipsis;box-shadow:0 4px 12px rgba(0,0,0,0.22)}
  form{position:fixed;pointer-events:auto;width:min(324px,94vw);background:#ffffff;border:1px solid #e5e7eb;box-shadow:0 16px 40px rgba(15,23,42,0.2),0 2px 8px rgba(15,23,42,0.08);border-radius:14px;padding:12px;display:block}
  .fh{display:flex;align-items:center;justify-content:space-between;margin-bottom:8px;font-size:12px;font-weight:600;color:#111827}
  .fh span{font-size:11px;font-weight:500;color:#6b7280}
  textarea{width:100%;padding:8px 10px;border:1px solid #d1d5db;border-radius:9px;resize:none;font-size:13px;line-height:1.45;color:#111827;background:#ffffff;outline:none}
  textarea:focus{border-color:#2563eb;box-shadow:0 0 0 3px rgba(37,99,235,0.14)}
  footer{display:flex;justify-content:flex-end;gap:6px;margin-top:8px}
  footer button{cursor:pointer;border:none;border-radius:8px;padding:6px 12px;font-size:12.5px;font-weight:600}
  #cancel{background:transparent;color:#525866}
  #cancel:hover{background:#f3f4f6;color:#111827}
  #save{background:#18181b;color:#ffffff}
  #save:hover{background:#27272a}
  </style><div id="shield" hidden></div><div id="rect" hidden><span id="tag"></span></div>
  <div id="laser" hidden></div><div id="bar"><button id="move" title="移到另一侧">↔</button><span id="status" role="status" aria-live="polite">AgentReview</span><button id="pick" title="Alt + A">◎ 批注</button><button id="full" title="包括屏幕外内容，请先检查隐私">整页</button><button id="pause" title="冻结 CSS 动画与视频">⏸ 动画</button><button id="record">● 录制</button><button id="undo" hidden>撤回</button><button id="send" hidden>发送</button></div>
  <form hidden><div class="fh">这里想怎么改？<span>⌘↵ 保存</span></div><textarea aria-label="修改意见" rows="3" maxlength="4000" placeholder="写下修改意见，支持直接描述效果…"></textarea><footer><button type="button" id="cancel">取消</button><button id="save">添加</button></footer></form>`;
  const $ = (id) => root.getElementById(id);
  const form = root.querySelector("form"),
    input = root.querySelector("textarea"),
    shield = $("shield"),
    rect = $("rect");
  let start,
    selected,
    hoverEl = null,
    walkStack = [],
    lockedPt = null,
    paused = false,
    pausedAnims = [],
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
    if (busy || latest.readonly) return;
    busy = true;
    pending = { action, ...fields };
  }
  function mode(on) {
    shield.hidden = !on;
    rect.hidden = true;
    form.hidden = true;
    $("pick").classList.toggle("on", on);
    start = selected = hoverEl = lockedPt = null;
    walkStack = [];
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
  click("full", () => {
    if (recording || !confirm("将截取整个网页，包括屏幕外内容。请确认没有敏感信息。")) return;
    mode(false);
    selected = {box:[0,0,1,1], kind:"web_page", title:document.title.slice(0,120),
      url:location.origin + location.pathname, viewport:[innerWidth, innerHeight]};
    form.hidden = false;
    form.style.left = "12px";
    form.style.top = "12px";
    input.focus({preventScroll:true});
    enqueue("capture", {full:true});
  });
  function togglePause() {
    paused = !paused;
    let st = document.getElementById("ar-pause-anim");
    if (paused) {
      if (!st) {
        st = document.createElement("style");
        st.id = "ar-pause-anim";
        st.textContent =
          "*, *::before, *::after { animation-play-state: paused !important; transition: none !important; }";
        (document.head || document.documentElement).appendChild(st);
      }
      document.querySelectorAll("video").forEach((v) => {
        if (!v.paused) {
          v.dataset.arWasPlaying = "1";
          v.pause();
        }
      });
      pausedAnims = [];
      try {
        for (const anim of document.getAnimations()) {
          if (anim.playState === "running") {
            anim.pause();
            pausedAnims.push(anim);
          }
        }
      } catch {}
      $("pause").classList.add("on");
      $("pause").textContent = "▶ 动画";
      tell("已冻结页面动画与视频");
    } else {
      st?.remove();
      document.querySelectorAll("video[data-ar-was-playing]").forEach((v) => {
        delete v.dataset.arWasPlaying;
        v.play().catch(() => {});
      });
      for (const anim of pausedAnims) {
        try {
          anim.play();
        } catch {}
      }
      pausedAnims = [];
      $("pause").classList.remove("on");
      $("pause").textContent = "⏸ 动画";
      tell("已恢复页面动画");
    }
  }
  click("pause", togglePause);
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
  const privateArea = "[data-private],[data-agentreview-mask]";
  const hiddenControls = "input,textarea,select,iframe,[contenteditable],[role=textbox],[role=combobox]," + privateArea;
  function selector(el, structuralOnly = false) {
    const path = [];
    for (let e = el; e && path.length < 10; e = e.parentElement) {
      if (!structuralOnly) {
        const attr = e.hasAttribute("data-testid") ? "data-testid" : "data-test-id";
        const tid = e.getAttribute(attr);
        const prefix = e.id ? "#" + CSS.escape(e.id) : tid ? `[${attr}="${CSS.escape(tid)}"]` : "";
        if (prefix && document.querySelectorAll(prefix).length === 1) {
          path.unshift(prefix);
          break;
        }
      }
      const i = e.parentElement
        ? Array.from(e.parentElement.children).indexOf(e) + 1
        : 1;
      path.unshift(e.localName + ":nth-child(" + i + ")");
    }
    const value = path.join(" > ");
    return value.length <= 800 && document.querySelectorAll(value).length === 1 ? value : "";
  }
  function reactComponentName(el) {
    try {
      const key = Object.keys(el).find(
        (k) => k.startsWith("__reactFiber$") || k.startsWith("__reactInternalInstance$"),
      );
      if (!key) return "";
      let fiber = el[key];
      for (let hops = 0; fiber && hops < 12; hops++, fiber = fiber.return) {
        const t = fiber.type;
        if (typeof t === "function" || (typeof t === "object" && t)) {
          const name = t.displayName || t.name || t.render?.displayName || t.render?.name;
          if (name && !name.startsWith("_")) return String(name).slice(0, 80);
        }
      }
    } catch {}
    return "";
  }
  function drawEl(el) {
    if (!el || el === host || el === document.documentElement) return null;
    const r = el.getBoundingClientRect();
    const l = Math.max(0, r.left),
      t = Math.max(0, r.top);
    const w = Math.min(innerWidth, r.right) - l;
    const h = Math.min(innerHeight, r.bottom) - t;
    if (w < 1 || h < 1) return null;
    Object.assign(rect.style, {
      left: l + "px",
      top: t + "px",
      width: w + "px",
      height: h + "px",
    });
    rect.hidden = false;
    $("tag").style.top = t > 28 ? "-25px" : "2px";
    $("tag").textContent =
      el.localName + (el.id ? "#" + el.id : "") + " · Tab 扩父级";
    hoverEl = el;
    return { el, drag: false, l, t, w, h };
  }
  function draw(e, { preserveWalk = false } = {}) {
    const x = Math.min(innerWidth, Math.max(0, e.clientX)),
      y = Math.min(innerHeight, Math.max(0, e.clientY));
    const drag = start && Math.hypot(x - start.x, y - start.y) > 5;
    if (!drag) {
      if (preserveWalk && hoverEl) return drawEl(hoverEl);
      if (
        lockedPt &&
        hoverEl &&
        Math.hypot(x - lockedPt.x, y - lockedPt.y) <= 4
      ) {
        return drawEl(hoverEl);
      }
      lockedPt = null;
      walkStack = [];
      const el = target(x, y);
      if (!el) return;
      return drawEl(el);
    }
    hoverEl = null;
    lockedPt = null;
    walkStack = [];
    const l = Math.min(x, start.x),
      t = Math.min(y, start.y),
      w = Math.abs(x - start.x),
      h = Math.abs(y - start.y);
    if (w < 1 || h < 1) return;
    Object.assign(rect.style, {
      left: l + "px",
      top: t + "px",
      width: w + "px",
      height: h + "px",
    });
    rect.hidden = false;
    $("tag").style.top = t > 28 ? "-25px" : "2px";
    $("tag").textContent = `自由选区 ${Math.round(w)}×${Math.round(h)}`;
    return { el: target(x, y), drag: true, l, t, w, h };
  }
  shield.onpointerdown = (e) => {
    if (e.button !== 0 || busy || !form.hidden || !e.isTrusted) return;
    shield.setPointerCapture(e.pointerId);
    start = { x: e.clientX, y: e.clientY };
    draw(e, { preserveWalk: true });
  };
  shield.onpointermove = (e) => {
    if (!busy && form.hidden) draw(e);
  };
  shield.onpointercancel = () => mode(false);
  shield.onpointerup = (e) => {
    if (!start || !e.isTrusted) return;
    const r = draw(e, { preserveWalk: true });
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
    const privateNode = !drag && !!el.closest(privateArea);
    const masked = !drag && (el.closest(hiddenControls) || el.querySelector(hiddenControls));
    const compName = drag || masked ? "" : reactComponentName(el);
    const details = drag
      ? {}
      : privateNode
      ? {masked: true, text: ""}
      : masked
      ? {masked: true, tag: el.localName, selector: selector(el, true), text: "", rectPx: [Math.round(w), Math.round(h)]}
      : {
          selector: selector(el),
          tag: el.localName,
          ...(el.id ? { dom_id: el.id.slice(0, 80) } : {}),
          ...(el.classList?.length
            ? { dom_classes: Array.from(el.classList).slice(0, 8) }
            : {}),
          ...(el.getAttribute("data-testid")
            ? { testid: el.getAttribute("data-testid").slice(0, 80) }
            : {}),
          ...(el.getAttribute("aria-label")
            ? { ariaLabel: el.getAttribute("aria-label").slice(0, 120) }
            : {}),
          ...(el.getAttribute("role")
            ? { role: el.getAttribute("role").slice(0, 40) }
            : {}),
          ...(compName ? { component: compName } : {}),
          text: (el.innerText || "").trim().slice(0, 180),
          color: style.color,
          background: style.backgroundColor,
          fontSize: style.fontSize,
          display: style.display,
          padding: style.padding,
          margin: style.margin,
          rectPx: [Math.round(w), Math.round(h)],
        };
    selected = {
      box,
      kind: drag ? "web_region" : "web_element",
      ...details,
      ...(!masked && !drag ? {title:(document.title || "").slice(0, 120)} : {}),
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
      if (!e.isTrusted || latest.readonly) return;
      const onToolbar = e.composedPath().includes(host);
      if (onToolbar) e.stopImmediatePropagation();
      if (e.isComposing || e.keyCode === 229) return;
      if (onToolbar) {
        if ((e.ctrlKey || e.metaKey) && e.key === "Enter") form.requestSubmit();
      }
      if (
        !shield.hidden &&
        form.hidden &&
        !start &&
        hoverEl &&
        (e.key === "Tab" || e.key === "ArrowUp" || e.key === "ArrowDown")
      ) {
        const up = e.key === "ArrowUp" || (e.key === "Tab" && !e.shiftKey);
        if (up) {
          const next = hoverEl.parentElement;
          if (next && next !== document.body && next !== document.documentElement) {
            e.preventDefault();
            e.stopImmediatePropagation();
            walkStack.push(hoverEl);
            const r = hoverEl.getBoundingClientRect();
            if (!lockedPt) lockedPt = { x: r.left + r.width / 2, y: r.top + r.height / 2 };
            drawEl(next);
            return;
          }
        } else if (walkStack.length) {
          e.preventDefault();
          e.stopImmediatePropagation();
          drawEl(walkStack.pop());
          return;
        }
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
        if (done === "capture" && selected) input.focus({preventScroll:true});
      }
      if (s.readonly) {
        if (paused) togglePause();
        mode(false);
        for (const id of ["pick","full","record","pause","undo","send","laser"]) $(id).hidden = true;
        $("status").textContent = "已转交 · 此页只读";
        return;
      }
      recording = s.recording;
      if (!recording) $("laser").hidden = true;
      $("pick").hidden = $("full").hidden = recording;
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
          ? "录制中…"
          : s.waiting
            ? "已提交"
            : s.linked && s.agent
              ? "AgentReview · " + s.agent
              : "AgentReview";
      }
    },
  };
})();
