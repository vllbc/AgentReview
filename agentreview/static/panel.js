const $ = (id) => document.getElementById(id),
  api = "/api/reviews",
  text = $("note").querySelector("textarea");
let s,
  p = 1,
  v,
  pair = false,
  z = 100,
  box,
  busy = false,
  reply,
  drag;
const url = () => api + "/" + s.id,
  meta = () => s.versions[v - 1],
  max = () => Math.max(meta().pages, pair ? s.versions[v - 2].pages : 0);
const name = {
  open: "待提交",
  draft: "草稿",
  submitted: "待修改",
  review: "待验收",
  accepted: "已接受",
  approved: "已验收",
};
function node(tag, t, cl) {
  let n = document.createElement(tag);
  n.textContent = t;
  if (cl) n.className = cl;
  return n;
}
function options(id, rows, value) {
  $(id).replaceChildren(...rows.map(([val, t]) => new Option(t, val)));
  $(id).value = value;
}
async function req(path, body) {
  const form = body instanceof FormData,
    r = await fetch(
      path,
      body
        ? {
            method: "POST",
            body: form ? body : JSON.stringify(body),
            headers: form
              ? { "X-Review": 1 }
              : { "X-Review": 1, "Content-Type": "application/json" },
          }
        : {},
    );
  const data = await r.json();
  if (!r.ok)
    throw Error(
      typeof data.detail == "string" ? data.detail : "文件或输入不正确",
    );
  return data;
}
async function run(fn) {
  if (busy) return;
  busy = true;
  $("msg").textContent = "正在处理…";
  try {
    await fn();
    $("msg").textContent = "";
  } catch (e) {
    $("msg").textContent = e.message;
  } finally {
    busy = false;
  }
}
async function history() {
  const a = await req(api);
  options(
    "list",
    [["", "历史记录"], ...a.map((x) => [x.id, x.name + " · v" + x.version])],
    s?.id || "",
  );
}
function setState(next, reset = false) {
  if (reset) {
    p = 1;
    pair = false;
    z = 100;
  } else if (next.version > s.version) pair = true;
  s = next;
  v = s.version;
  location.hash = s.id;
  $("full").href = "/#" + s.id;
  $("empty").hidden = true;
  $("work").hidden = false;
  close();
  render();
}
function open(id) {
  run(async () => {
    if (/^[a-f0-9]{32}$/.test(id)) setState(await req(api + "/" + id), true);
    await history();
  });
}
$("list").onchange = (e) => open(e.target.value);
window.onhashchange = () => {
  if (location.hash.slice(1) !== s?.id) open(location.hash.slice(1));
};
for (let id of ["file", "update"])
  $(id).onchange = (e) => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) return;
    run(async () => {
      let data = new FormData();
      data.append("file", file);
      if(id==="file") data.append("use_default","true");
      if (id === "update") data.append("version", s.version);
      if (id === "update" && s.batch) data.append("batch", s.batch);
      setState(
        await req(id === "file" ? api : url() + "/revision", data),
        id === "file",
      );
      await history();
    });
  };
function write(path, fields) {
  run(async () =>
    setState(await req(url() + path, { version: s.version, ...fields })),
  );
}
function close() {
  reply = null;
  box = null;
  text.value = "";
  $("note").hidden = true;
}
function move(n) {
  close();
  p = n;
  render();
}
$("prev").onclick = () => move(p - 1);
$("next").onclick = () => move(p + 1);
$("pages").onchange = (e) => move(+e.target.value);
$("versions").onchange = (e) => {
  v = +e.target.value;
  pair = false;
  move(p);
};
$("compare").onclick = () => {
  pair = !pair;
  move(p);
};
$("zoom").onclick = () => {
  z = z === 100 ? 150 : z === 150 ? 200 : 100;
  render();
};
$("cancel").onclick = () => move(p);
const retry=()=>s.linked && s.status==="submitted" && ["blocked","uncertain"].includes(s.delivery);
$("send").onclick = () => {
 if(retry() && s.delivery==="uncertain" && !confirm("先检查原会话，确认未收到后再重试。"))return;
 write("/submit",{notify:!!s.linked,retry:retry()?s.batch:null});
};
$("note").onsubmit = (e) => {
  e.preventDefault();
  if (!text.value.trim()) return;
  const t = text.value.trim();
  if (reply) write("/comments/" + reply, { status: "open", reply: t });
  else write("/comments", { page: p, box, text: t });
};
function area(el, b, label, warn = false) {
  let a = node("span", "", warn ? "area warn" : "area");
  ["left", "top", "width", "height"].forEach(
    (k, i) => (a.style[k] = 100 * b[i] + "%"),
  );
  if (label) {
    const badge = node("em", label);
    if (b[1] < 0.1) {
      badge.style.bottom = "auto";
      badge.style.top = "100%";
    }
    if (b[0] > 0.8) {
      badge.style.left = "auto";
      badge.style.right = "0";
    }
    a.append(badge);
  }
  el.append(a);
  return a;
}
function sheet(version, edit) {
  let el = node("div", "", "sheet");
  if (pair) {
    const wrap = node("div", "", "sheet-wrap");
    const cap = node(
      "div",
      (version === v ? "修订版 v" : "对比基准 v") + version,
      version === v ? "sheet-cap curr" : "sheet-cap",
    );
    wrap.append(cap, el);
    $("sheets").append(wrap);
  } else {
    $("sheets").append(el);
  }
  if (s.versions[version - 1].pages < p) {
    el.textContent = "此版本无该页";
    return;
  }
  let im = new Image();
  im.src = url() + "/pages/" + version + "/" + p;
  im.alt = "第 " + p + " 页";
  el.append(im);
  s.comments.forEach((c, i) => {
    if (c.page === p && c.version <= version && c.status !== "accepted")
      area(el, c.box, String(i + 1));
  });
  if (pair && version === v)
    meta()
      .changes.filter((a) => a.page === p)
      .forEach((a) =>
        area(el, a.box, a.unexpected ? "框外" : "变化", a.unexpected),
      );
  if (!edit) return;
  const point = (e) => {
    let r = el.getBoundingClientRect();
    return [(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height].map(
      (x) => Math.min(1, Math.max(0, x)),
    );
  };
  el.onpointerdown = (e) => {
    if (busy || e.button || !im.complete || !$("note").hidden) return;
    el.setPointerCapture(e.pointerId);
    drag = point(e);
  };
  el.onpointermove = (e) => {
    if (!drag) return;
    let [x, y] = point(e),
      [u, t] = drag;
    box = [Math.min(x, u), Math.min(y, t), Math.abs(x - u), Math.abs(y - t)];
    el.querySelector(".temp")?.remove();
    area(el, box, "").classList.add("temp");
  };
  el.onpointercancel = () => {
    drag = null;
    render();
  };
  el.onpointerup = (e) => {
    if (!drag) return;
    el.onpointermove(e);
    let [x, y] = drag;
    drag = null;
    if (box[2] < 0.008 || box[3] < 0.008)
      box = [
        Math.min(0.9, Math.max(0, x - 0.05)),
        Math.min(0.9, Math.max(0, y - 0.05)),
        0.1,
        0.1,
      ];
    el.querySelector(".temp")?.remove();
    area(el, box, "+");
    compose("第 " + p + " 页 · 新批注");
  };
}
function compose(t) {
  $("locationText").textContent = t;
  $("note").hidden = false;
  text.focus();
}
function render() {
  drag = null;
  p = Math.max(1, Math.min(max(), p));
  options(
    "pages",
    Array.from({ length: max() }, (_, i) => [i + 1, i + 1 + " / " + max()]),
    p,
  );
  options(
    "versions",
    s.versions.map((t) => [t.version, "v" + t.version]),
    v,
  );
  $("prev").disabled = p === 1;
  $("next").disabled = p === max();
  $("compare").disabled = v === 1;
  $("compare").textContent = pair ? "退出对照" : "对照";
  $("zoom").textContent = z + "%";
  $("sheets").style.width = z + "%";
  $("sheets").className = pair ? "pair" : "";
  let strip = $("thumbs");
  if (!strip) {
    strip = node("div", "");
    strip.id = "thumbs";
    $("canvas").after(strip);
  }
  strip.replaceChildren();
  if (meta().pages > 1) {
    for (let n = 1; n <= meta().pages; n++) {
      const thumb = node("button", "");
      thumb.disabled = n === p;
      thumb.setAttribute("aria-label", "查看第 " + n + " 页");
      const image = new Image();
      image.loading = "lazy";
      image.src = url() + "/pages/" + v + "/" + n;
      thumb.append(image, node("span", n));
      thumb.onclick = () => move(n);
      strip.append(thumb);
    }
    const current = strip.querySelector(":disabled");
    if (current)
      strip.scrollLeft =
        current.offsetLeft - strip.offsetLeft - strip.clientWidth / 2 + 40;
  }
  $("sheets").replaceChildren();
  if (pair) sheet(v - 1, false);
  sheet(v, v === s.version);
  $("oldlabel").textContent = pair
    ? "原稿 v" + (v - 1) + " → 修订 v" + v
    : v === s.version
      ? "点击或拖框添加批注"
      : "历史版本 · 只读";
  const un = [
    ...new Set(
      meta()
        .changes.filter((a) => a.unexpected)
        .map((a) => a.page),
    ),
  ];
  $("hint").replaceChildren();
  if (un.length) {
    $("hint").append("请复核选区外变化 ");
    for (let n of un) {
      let b = node("button", "第 " + n + " 页");
      b.onclick = () => {
        pair = true;
        move(n);
      };
      $("hint").append(b);
    }
  }
  $("count").textContent = s.comments.length + " 条批注";
  $("statusText").textContent =
    s.status === "draft" && s.version > 1 ? "待重新提交" : name[s.status];
  const openCount = s.comments.filter((c) => c.status === "open").length;
  $("send").disabled =
    (!retry() && openCount === 0) || v !== s.version || s.delivery === "sending";
  $("send").textContent = s.linked
    ? retry()
      ? `重试发送至 ${s.agent||"T3"}`
      : openCount > 0
        ? `发送给 ${s.agent||"T3"} 修改 (${openCount})`
        : s.status === "submitted"
          ? `等待 ${s.agent||"T3"} 改稿`
          : "无待提交批注"
    : openCount > 0
      ? `本地提交 (${openCount})`
      : s.status === "submitted"
        ? "等待上传新版"
        : "无待提交批注";
  if (!s.linked && s.status==="submitted") $("statusText").textContent="本地已提交 · 未发送给 AI";
  if(retry())$("statusText").textContent="请检查接收端";
  $("exportLink").href = url() + "/feedback?include_accepted=1";
  const exportBase = (meta().name || s.name || s.id).replace(/\.[^.]+$/, "");
  $("exportLink").download = exportBase + "-feedback-v" + s.version + ".json";
  $("comments").replaceChildren();
  s.comments.forEach((c, i) => {
    let a = node("article", ""),
      row = node("div", "", "line"),
      go = node("button", "#" + (i + 1) + " · 第 " + c.page + " 页");
    go.onclick = () => {
      if (c.page > meta().pages || v < c.version) v = c.version;
      move(c.page);
      $("canvas").scrollIntoView();
    };
    row.append(
      go,
      node("small", name[c.status]),
      node("small", "v" + c.version, "push"),
    );
    a.append(row, node("p", c.text));
    c.replies.forEach((t) => a.append(node("p", "↳ " + t)));
    if (v === s.version) {
      let controls = node("div", "", "line"),
        b = node("button", "继续修改");
      b.onclick = () => {
        move(Math.min(max(), c.page));
        reply = c.id;
        compose("回复 #" + (i + 1));
      };
      controls.append(b);
      if (c.status !== "accepted") {
        let ok = node("button", "接受", "dark");
        ok.onclick = () => write("/comments/" + c.id, { status: "accepted" });
        controls.append(ok);
      }
      a.append(controls);
    }
    $("comments").append(a);
  });
}
open(location.hash.slice(1));
setInterval(async () => {
  if (!s || busy || drag || !$("note").hidden || document.hidden) return;
  const current = s;
  try {
    let next = await req(url());
    if (
      current === s &&
      !busy &&
      $("note").hidden &&
      !drag && (next.version > s.version || JSON.stringify(next) !== JSON.stringify(s))
    ) {
      if (next.version === s.version) {
        s = next;
        render();
        return;
      }
      setState(next);
      await history();
    }
  } catch {}
}, 2200);
