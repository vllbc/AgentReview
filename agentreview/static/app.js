(() => {
  if (window.__AGENTREVIEW_APP_BOOTED__) return;
  window.__AGENTREVIEW_APP_BOOTED__ = true;

  const ZOOM_STEPS = [0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 2.5];
  const BASE_STAGE_WIDTH = 820;
  const POLL_INTERVAL_MS = 2000;
  // A non-secret routing identifier, scoped by origin and tab. The HttpOnly
  // cookie for this path stays in the browser and is never read by JS.
  const viewKey = 'agentreview.view';
  const selectorPattern = /^[a-f0-9]{32}$/;
  let channel = '';
  let checkingSession = false;
  let sessionTimer = null;
  let disconnected = false;

  function tabEndpoint(url) {
    if (!selectorPattern.test(channel) || !url.startsWith('/api/')) throw new Error('请重新连接 AgentReview。');
    return '/api/view/' + channel + url.slice(4);
  }

  function rememberChannel(value) {
    channel = value || '';
    try {
      if (value) sessionStorage.setItem(viewKey, value);
      else sessionStorage.removeItem(viewKey);
    } catch { /* Storage disabled. Access lasts only for the open page. */ }
  }

  const store = {
    scope: null,
    reviews: [],
    allReviews: [],
    agentData: null,
    selectedAgentDraft: 'auto',
    state: null,
    lastStateSignature: '',
    currentPage: 1,
    zoom: 'fit', // 'fit' | number
    activeCommentId: null,
    commentsHiddenByUser: false,
    thumbsRenderKey: '',
    elementsCache: new Map(), // "rid:v:p" -> elements[]
    hoveredElement: null,
    draftBox: null, // [x, y, w, h]
    recording: null, // active canvas recorder session
    pendingRecording: null, // { blob, url, mime, durationMs, page, keyframes, transcript }
    pollTimer: null,
    pollInFlight: false,
    awaitingRevision: false,
    suppressHashChange: false,
    busy: false,
  };

  const el = {
    app: document.getElementById('app'),
    brandHome: document.getElementById('brand-home'),
    reviewSwitcherWrap: document.getElementById('review-switcher-wrap'),
    reviewSelect: document.getElementById('review-select'),
    reviewStatusBadge: document.getElementById('review-status-badge'),
    reviewActions: document.getElementById('review-actions'),

    agentPillBtn: document.getElementById('agent-pill-btn'),
    agentPillDot: document.getElementById('agent-pill-dot'),
    agentPillLabel: document.getElementById('agent-pill-label'),

    hubAgentDot: document.getElementById('hub-agent-dot'),
    hubAgentName: document.getElementById('hub-agent-name'),
    hubAgentSub: document.getElementById('hub-agent-sub'),
    hubSessionBadge: document.getElementById('hub-session-badge'),
    hubNewSessionBtn: document.getElementById('hub-new-session-btn'),
    hubAgentConfigBtn: document.getElementById('hub-agent-config-btn'),
    copyPresentCmdBtn: document.getElementById('copy-present-cmd-btn'),
    webLaunchForm: document.getElementById('web-launch-form'),
    webUrlInput: document.getElementById('web-url-input'),
    webLaunchBtn: document.getElementById('web-launch-btn'),

    agentModal: document.getElementById('agent-modal'),
    agentModalCloseBtn: document.getElementById('agent-modal-close-btn'),
    agentSettingsForm: document.getElementById('agent-settings-form'),
    agentOptionsGrid: document.getElementById('agent-options-grid'),
    agentCliFields: document.getElementById('agent-cli-fields'),
    agentProjectInput: document.getElementById('agent-project-input'),
    agentPickFolderBtn: document.getElementById('agent-pick-folder-btn'),
    agentSessionInput: document.getElementById('agent-session-input'),
    agentSessionBar: document.getElementById('agent-session-bar'),
    agentSessionDesc: document.getElementById('agent-session-desc'),
    agentResetSessionBtn: document.getElementById('agent-reset-session-btn'),
    agentModalError: document.getElementById('agent-modal-error'),
    agentCancelBtn: document.getElementById('agent-cancel-btn'),
    agentSaveBtn: document.getElementById('agent-save-btn'),

    recordBtn: document.getElementById('record-btn'),
    recordBtnLabel: document.getElementById('record-btn-label'),
    submitBatchBtn: document.getElementById('submit-batch-btn'),
    submitBatchLabel: document.getElementById('submit-batch-label'),
    moreMenuBtn: document.getElementById('more-menu-btn'),
    moreMenu: document.getElementById('more-menu'),
    toggleCommentsMenuBtn: document.getElementById('toggle-comments-menu-btn'),
    toggleCommentsMenuLabel: document.getElementById('toggle-comments-menu-label'),
    savePagePngBtn: document.getElementById('save-page-png-btn'),

    errorBanner: document.getElementById('error-banner'),
    errorMessage: document.getElementById('error-message'),
    errorDismissBtn: document.getElementById('error-dismiss-btn'),

    emptyState: document.getElementById('empty-state'),
    recentReviewsSection: document.getElementById('recent-reviews-section'),
    recentReviewsCount: document.getElementById('recent-reviews-count'),
    recentReviewsList: document.getElementById('recent-reviews-list'),

    workspace: document.getElementById('workspace'),
    thumbnailsPanel: document.getElementById('thumbnails-panel'),
    thumbnailsList: document.getElementById('thumbnails-list'),

    recordingBar: document.getElementById('recording-bar'),
    recordingStatusText: document.getElementById('recording-status-text'),
    recordingLiveTranscript: document.getElementById('recording-live-transcript'),
    recordingVoiceBtn: document.getElementById('recording-voice-btn'),
    recordingVoiceLabel: document.getElementById('recording-voice-label'),
    recordingStopBtn: document.getElementById('recording-stop-btn'),

    canvasViewport: document.getElementById('canvas-viewport'),
    stageRow: document.getElementById('stage-row'),
    pageStage: document.getElementById('page-stage'),
    pageImage: document.getElementById('page-image'),
    laserLayer: document.getElementById('laser-layer'),
    pageOverlay: document.getElementById('page-overlay'),
    commentsLayer: document.getElementById('comments-layer'),
    hoverBox: document.getElementById('hover-box'),
    hoverLabel: document.getElementById('hover-label'),
    draftBox: document.getElementById('draft-box'),

    commentComposer: document.getElementById('comment-composer'),
    composerCoords: document.getElementById('composer-coords'),
    commentInput: document.getElementById('comment-input'),
    composerError: document.getElementById('composer-error'),
    commentCancelBtn: document.getElementById('comment-cancel-btn'),
    commentSaveBtn: document.getElementById('comment-save-btn'),

    canvasGuidePill: document.getElementById('canvas-guide-pill'),
    pageNav: document.getElementById('page-nav'),
    dockSepPages: document.getElementById('dock-sep-pages'),
    prevPageBtn: document.getElementById('prev-page-btn'),
    nextPageBtn: document.getElementById('next-page-btn'),
    pageIndicator: document.getElementById('page-indicator'),
    zoomOutBtn: document.getElementById('zoom-out-btn'),
    zoomResetBtn: document.getElementById('zoom-reset-btn'),
    zoomInBtn: document.getElementById('zoom-in-btn'),
    zoomLevel: document.getElementById('zoom-level'),

    commentsPanel: document.getElementById('comments-panel'),
    commentsTotalBadge: document.getElementById('comments-total-badge'),
    commentsList: document.getElementById('comments-list'),

    recordingModal: document.getElementById('recording-modal'),
    recordingPreviewVideo: document.getElementById('recording-preview-video'),
    recordingNoteInput: document.getElementById('recording-note-input'),
    recordingDownloadBtn: document.getElementById('recording-download-btn'),
    recordingSaveBtn: document.getElementById('recording-save-btn'),
    recordingDiscardBtn: document.getElementById('recording-discard-btn'),

    toastContainer: document.getElementById('toast-container'),
  };

  /* ---------------- Utilities ---------------- */

  function clamp01(v) {
    if (!Number.isFinite(v)) return 0;
    return Math.max(0, Math.min(1, v));
  }

  function clampBox(x, y, w, h) {
    const minSize = 0.015;
    let nw = Math.max(minSize, Math.min(1, Number(w) || 0.1));
    let nh = Math.max(minSize, Math.min(1, Number(h) || 0.08));
    let nx = Math.max(0, Math.min(1 - nw, Number(x) || 0));
    let ny = Math.max(0, Math.min(1 - nh, Number(y) || 0));

    nx = Number(nx.toFixed(4));
    ny = Number(ny.toFixed(4));
    nw = Number(Math.min(nw, 1 - nx).toFixed(4));
    nh = Number(Math.min(nh, 1 - ny).toFixed(4));

    if (nw <= 0) nw = 0.01;
    if (nh <= 0) nh = 0.01;
    if (nx + nw > 1) nx = Number((1 - nw).toFixed(4));
    if (ny + nh > 1) ny = Number((1 - nh).toFixed(4));
    return [nx, ny, nw, nh];
  }

  function safeBox(box) {
    if (!Array.isArray(box) || box.length < 4) return [0, 0, 1, 1];
    const x = clamp01(Number(box[0]));
    const y = clamp01(Number(box[1]));
    const w = Math.max(0.005, Math.min(1 - x, Number(box[2]) || 0));
    const h = Math.max(0.005, Math.min(1 - y, Number(box[3]) || 0));
    return [x, y, w, h];
  }

  function applyBoxStyles(node, box) {
    const [x, y, w, h] = safeBox(box);
    node.style.left = `${(x * 100).toFixed(3)}%`;
    node.style.top = `${(y * 100).toFixed(3)}%`;
    node.style.width = `${(w * 100).toFixed(3)}%`;
    node.style.height = `${(h * 100).toFixed(3)}%`;
  }

  function pageImageUrl(reviewId, version, page) {
    return tabEndpoint(`/api/reviews/${encodeURIComponent(reviewId)}/pages/${version}/${page}`);
  }

  function pageElementsUrl(reviewId, version, page) {
    return `/api/reviews/${encodeURIComponent(reviewId)}/elements/${version}/${page}`;
  }

  function currentElementsKey() {
    if (!store.state) return '';
    return `${store.state.id}:${store.state.version}:${store.currentPage}`;
  }

  async function ensurePageElements() {
    if (!store.state) return;
    const key = currentElementsKey();
    if (store.elementsCache.has(key)) return;
    store.elementsCache.set(key, []);
    try {
      const items = await apiRequest(pageElementsUrl(store.state.id, store.state.version, store.currentPage));
      if (Array.isArray(items)) {
        store.elementsCache.set(key, items);
      }
    } catch {
      // ignore element load failures; fallback to freehand click/drag
    }
  }

  function formatElementLabel(elem) {
    if (!elem) return '';
    if (elem.kind === 'html_element') {
      if (elem.id) return `#${elem.id}`;
      const tagMap = {
        h1: '标题', h2: '小标题', h3: '小标题',
        table: '表格', tr: '表格行', td: '单元格', th: '表头',
        svg: '图表', canvas: '图表', img: '图片',
        p: '段落', li: '列表项', button: '按钮', a: '链接',
      };
      const base = tagMap[elem.tag] || elem.tag || '元素';
      return elem.text ? `${base} · ${elem.text.slice(0, 18)}` : base;
    }
    if (elem.kind === 'pptx_shape') {
      if (elem.chart) return elem.chart.title ? `图表 · ${elem.chart.title.slice(0, 18)}` : '图表';
      if (elem.table) return `表格 (${elem.table.rows}×${elem.table.cols})`;
      if (elem.text) return `${elem.in_group ? '组合内 · ' : ''}${elem.text.slice(0, 18)}`;
      return elem.in_group ? '组合内图形' : (elem.name || '图形');
    }
    if (elem.kind === 'docx_text' || elem.kind === 'pdf_text') {
      if (elem.table_index) return `表格 · ${(elem.text || '').slice(0, 16)}`;
      if (elem.text) return elem.text.slice(0, 20);
      return '文本块';
    }
    return '';
  }

  function pickElementAt(nx, ny) {
    const items = store.elementsCache.get(currentElementsKey());
    if (!items || items.length === 0) return null;
    const pad = 0.004;
    let best = null;
    let bestArea = Infinity;
    for (const elem of items) {
      const b = elem.box;
      if (!b || b.length < 4) continue;
      const [ex, ey, ew, eh] = b;
      const area = ew * eh;
      if (area <= 0 || area > 0.85) continue;
      if (nx >= ex - pad && nx <= ex + ew + pad && ny >= ey - pad && ny <= ey + eh + pad) {
        if (area < bestArea) {
          bestArea = area;
          best = elem;
        }
      }
    }
    return best;
  }

  function setHoveredElement(elem) {
    if (store.hoveredElement === elem) return;
    store.hoveredElement = elem;
    el.pageOverlay.classList.toggle('has-hover', Boolean(elem));
    if (!elem) {
      el.hoverBox.hidden = true;
      return;
    }
    const [x, y, w, h] = safeBox(elem.box);
    applyBoxStyles(el.hoverBox, [x, y, w, h]);
    const label = formatElementLabel(elem);
    if (label) {
      el.hoverLabel.textContent = label;
      el.hoverLabel.hidden = false;
      el.hoverLabel.classList.toggle('is-below', y < 0.05);
      el.hoverLabel.classList.toggle('is-right', x > 0.72);
    } else {
      el.hoverLabel.hidden = true;
    }
    el.hoverBox.hidden = false;
  }

  function formatDuration(ms) {
    const sec = Math.max(1, Math.round((ms || 0) / 1000));
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  }

  function showError(msg) {
    el.errorMessage.textContent = msg || '操作失败，请稍后重试';
    el.errorBanner.hidden = false;
  }

  function clearError() {
    el.errorBanner.hidden = true;
  }

  function showToast(message) {
    const item = document.createElement('div');
    item.className = 'toast';
    item.textContent = message;
    el.toastContainer.appendChild(item);
    setTimeout(() => item.remove(), 2600);
  }

  async function extractErrorDetail(res) {
    try {
      const data = await res.json();
      if (data && typeof data.detail === 'string' && data.detail.trim()) return data.detail;
      if (data && Array.isArray(data.detail)) return data.detail.map((d) => d.msg || JSON.stringify(d)).join('；');
    } catch {
      // ignore
    }
    return `请求失败 (${res.status})`;
  }

  async function apiRequest(url, options = {}) {
    const method = (options.method || 'GET').toUpperCase();
    const isWrite = method !== 'GET' && method !== 'HEAD';
    const headers = new Headers(options.headers || {});
    if (isWrite) headers.set('X-Review', '1');
    if (options.json !== undefined) headers.set('Content-Type', 'application/json');

    const res = await fetch(tabEndpoint(url), {
      method,
      headers,
      body: options.json !== undefined ? JSON.stringify(options.json) : options.body,
    });
    if (res.status === 403) {
      void checkSession();
      throw new Error('当前连接已过期或超出授权范围，请用 agentreview browser 重新打开。');
    }
    if (!res.ok) throw new Error(await extractErrorDetail(res));
    return res.json();
  }

  function getLatestVerObj(state) {
    if (!state || !Array.isArray(state.versions) || state.versions.length === 0) {
      return { version: 1, name: state ? state.name : '', pages: 1 };
    }
    return state.versions[state.versions.length - 1];
  }

  function getActiveComments(state) {
    if (!state || !Array.isArray(state.comments)) return [];
    return state.comments.filter((c) => c.status === 'open' || c.status === 'submitted');
  }

  function getActiveRecordings(state) {
    if (!state || !Array.isArray(state.recordings)) return [];
    return state.recordings.filter((r) => r.status === 'open' || r.status === 'submitted');
  }

  function canRetry(s) {
    return Boolean(s && s.linked && s.status === 'submitted' && ['blocked', 'uncertain'].includes(s.delivery));
  }

  function setHashSilently(id) {
    const target = id ? `#${encodeURIComponent(id)}` : '';
    if (window.location.hash === target) return;
    store.suppressHashChange = true;
    if (target) window.location.hash = target;
    else history.pushState(null, '', window.location.pathname + window.location.search);
    setTimeout(() => { store.suppressHashChange = false; }, 0);
  }

  function getHashReviewId() {
    const raw = window.location.hash.replace(/^#/, '').trim();
    if (!raw) return '';
    try { return decodeURIComponent(raw); } catch { return raw; }
  }

  function downloadBlob(blob, filename) {
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  /* ---------------- Polling ---------------- */

  function stopPolling() {
    if (store.pollTimer) {
      clearInterval(store.pollTimer);
      store.pollTimer = null;
    }
    store.pollInFlight = false;
  }

  function syncPolling() {
    const s = store.state;
    const hasSubmitted = s && (
      getActiveComments(s).some((c) => c.status === 'submitted') ||
      getActiveRecordings(s).some((r) => r.status === 'submitted')
    );
    const shouldPoll = Boolean(s && s.status !== 'transferred' && (s.linked || hasSubmitted || store.awaitingRevision));
    if (!shouldPoll) {
      stopPolling();
      return;
    }
    if (store.pollTimer) return;

    const targetId = s.id;
    store.pollTimer = setInterval(async () => {
      if (!store.state || store.state.id !== targetId) {
        stopPolling();
        return;
      }
      if (store.pollInFlight || store.busy || store.draftBox || store.recording || document.hidden ||
          document.activeElement?.closest('.answer-form')) return;
      const current = store.state;
      store.pollInFlight = true;
      try {
        const fresh = await apiRequest(`/api/reviews/${encodeURIComponent(targetId)}`);
        if (store.state !== current || store.busy || store.draftBox || store.recording ||
            document.activeElement?.closest('.answer-form')) return;
        const nextSig = JSON.stringify(fresh);
        if (nextSig !== store.lastStateSignature) {
          const updatedVersion = fresh.version > current.version;
          if (updatedVersion || fresh.status !== 'submitted') {
            store.awaitingRevision = false;
          }
          applyState(fresh);
          if (updatedVersion) {
            showToast('AI 已更新文件');
            loadReviewsList();
          }
        }
      } catch {
        // silent retry
      } finally {
        store.pollInFlight = false;
      }
    }, POLL_INTERVAL_MS);
  }

  /* ---------------- State Transitions ---------------- */

  function applyState(nextState) {
    const prev = store.state;
    const isSame = prev && prev.id === nextState.id;

    store.state = nextState;
    store.lastStateSignature = JSON.stringify(nextState);

    if (!isSame) {
      store.awaitingRevision = false;
      store.currentPage = 1;
      store.activeCommentId = null;
      store.commentsHiddenByUser = false;
      store.thumbsRenderKey = '';
      closeComposer();
    } else if (prev.version !== nextState.version) {
      store.activeCommentId = null;
      closeComposer();
    }

    const totalPages = Math.max(1, Number(getLatestVerObj(nextState).pages) || 1);
    if (store.currentPage > totalPages) store.currentPage = totalPages;
    if (store.currentPage < 1) store.currentPage = 1;

    const idx = store.reviews.findIndex((r) => r.id === nextState.id);
    const summary = { id: nextState.id, name: nextState.name, version: nextState.version };
    if (idx >= 0) store.reviews[idx] = summary;
    else store.reviews.unshift(summary);

    syncPolling();
    render();
  }

  async function loadReviewsList() {
    try {
      const list = await apiRequest('/api/reviews?all=1');
      if (Array.isArray(list)) {
        store.allReviews = list;
        store.reviews = list.filter((r) => !r.kind || r.kind === 'document');
        renderReviewSwitcher();
        renderRecentReviews();
      }
    } catch (err) {
      showError(err.message);
    }
  }

  async function loadAgentConfig() {
    if (store.scope) {
      el.agentPillBtn.hidden = true;
      el.hubAgentConfigBtn.hidden = true;
      el.webLaunchForm.hidden = true;
      return;
    }
    try {
      const data = await apiRequest('/api/agent');
      store.agentData = data;
      renderAgentSummary();
    } catch {
      el.agentPillBtn.hidden = true;
      el.hubAgentConfigBtn.hidden = true;
    }
  }

  function formatShortPath(p) {
    if (!p) return '';
    const parts = String(p).split('/').filter(Boolean);
    if (parts.length <= 2) return p;
    return `…/${parts.slice(-2).join('/')}`;
  }

  function renderAgentSummary() {
    const data = store.agentData;
    if (!data) return;
    const cfg = data.configured || { agent: 'auto' };
    const agent = cfg.agent || 'auto';
    const clients = data.clients || { codex: 'Codex', claude: 'Claude Code', gemini: 'Gemini CLI' };
    const isCli = Boolean(clients[agent]);
    const session = data.session || {};
    const turns = Number(session.turns) || 0;

    let shortLabel = '自动适配';
    if (isCli) shortLabel = clients[agent];
    else if (agent === 't3') shortLabel = 'T3 Code';
    else if (agent === 'manual') shortLabel = '手动复制';

    const connected = isCli || agent === 't3' || (agent === 'auto' && data.has_t3);
    el.agentPillLabel.textContent = shortLabel;
    el.agentPillDot.classList.toggle('is-active', connected);
    el.agentPillBtn.classList.toggle('is-connected', connected);

    el.hubAgentDot.classList.toggle('is-active', connected);
    el.hubAgentName.textContent = isCli
      ? `${clients[agent]} · 连续会话`
      : agent === 't3'
        ? 'T3 Code · 原会话'
        : agent === 'manual'
          ? '手动复制指令'
          : '自动适配';

    if (isCli) {
      el.hubAgentSub.textContent = cfg.project
        ? `工作目录：${formatShortPath(cfg.project)}`
        : '请配置项目目录';
      el.hubSessionBadge.hidden = false;
      el.hubSessionBadge.textContent = turns > 0
        ? `已延续 ${turns} 轮`
        : cfg.session_id
          ? '指定会话就绪'
          : '新会话就绪';
      el.hubNewSessionBtn.hidden = turns === 0;
    } else {
      el.hubAgentSub.textContent = agent === 'manual'
        ? '每次提交生成简短指令，可粘贴到任意 AI 对话'
        : '优先识别当前活跃对话，或点击右侧绑定本机 Claude Code / Codex / OpenCode / Gemini';
      el.hubSessionBadge.hidden = true;
      el.hubNewSessionBtn.hidden = true;
    }
  }

  function setAgentModalError(msg) {
    if (!msg) {
      el.agentModalError.textContent = '';
      el.agentModalError.hidden = true;
      return;
    }
    el.agentModalError.textContent = msg;
    el.agentModalError.hidden = false;
  }

  function renderAgentModalOptions() {
    const data = store.agentData || {
      configured: { agent: 'auto' },
      installed: {},
      clients: { codex: 'Codex', claude: 'Claude Code', gemini: 'Gemini CLI' },
      has_t3: false,
    };
    const installed = data.installed || {};
    const options = [
      { id: 'claude', name: 'Claude Code', desc: '同一项目自动用 --resume 延续对话', cli: true },
      { id: 'codex', name: 'Codex CLI', desc: '选择指定会话后排队续发', cli: true },
      { id: 'opencode', name: 'OpenCode', desc: '本地 HTTP/终端直投原对话', cli: true },
      { id: 'gemini', name: 'Gemini CLI', desc: '指定会话 ID 后续接', cli: true },
      { id: 'pi', name: 'Pi', desc: '按会话 ID 续接', cli: true },
      { id: 'agy', name: 'Antigravity CLI', desc: '指定对话 ID 续接，否则开启新对话', cli: true },
      { id: 'auto', name: '自动适配', desc: '自动识别当前活跃对话，其他环境生成复制指令', cli: false },
      { id: 'manual', name: '手动复制', desc: '不唤起终端，生成安全指令手动粘贴', cli: false },
    ];
    if (data.has_t3) {
      const autoIdx = options.findIndex((o) => o.id === 'auto');
      options.splice(autoIdx >= 0 ? autoIdx : options.length, 0, {
        id: 't3',
        name: 'T3 Code',
        desc: '固定回传启动时的 T3 原对话',
        cli: false,
      });
    }

    el.agentOptionsGrid.innerHTML = '';
    for (const opt of options) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'agent-option-card';
      btn.dataset.agentId = opt.id;
      const isAvail = !opt.cli || Boolean(installed[opt.id]);
      if (!isAvail) btn.classList.add('is-unavailable');
      if (store.selectedAgentDraft === opt.id) btn.classList.add('is-selected');

      const top = document.createElement('div');
      top.className = 'agent-option-top';
      const nameSpan = document.createElement('span');
      nameSpan.className = 'agent-option-name';
      nameSpan.textContent = opt.name;
      top.appendChild(nameSpan);

      if (opt.cli) {
        const pill = document.createElement('span');
        pill.className = `agent-avail-pill ${isAvail ? 'is-ok' : 'is-missing'}`;
        pill.textContent = isAvail ? '已安装' : '未安装';
        top.appendChild(pill);
      }

      const desc = document.createElement('span');
      desc.className = 'agent-option-desc';
      desc.textContent = opt.desc;

      btn.append(top, desc);
      btn.addEventListener('click', () => {
        store.selectedAgentDraft = opt.id;
        setAgentModalError('');
        renderAgentModalOptions();
      });
      el.agentOptionsGrid.appendChild(btn);
    }

    const isCliSelected = ['claude', 'codex', 'gemini', 'pi', 'agy'].includes(store.selectedAgentDraft);
    el.agentCliFields.hidden = !isCliSelected;
    el.agentPickFolderBtn.hidden = !data.can_pick_folder;

    const cfg = data.configured || {};
    const session = data.session || {};
    const sameAgent = isCliSelected && cfg.agent === store.selectedAgentDraft;
    if (sameAgent && session.session_id) {
      const turns = Number(session.turns) || 0;
      el.agentSessionBar.hidden = false;
      el.agentSessionDesc.textContent = turns > 0
        ? `已延续 ${turns} 轮 · ID ${String(session.session_id).slice(0, 8)}…`
        : `待开始新对话 · ID ${String(session.session_id).slice(0, 8)}…`;
      el.agentResetSessionBtn.disabled = turns === 0;
    } else {
      el.agentSessionBar.hidden = true;
    }
  }

  async function openAgentModal() {
    await loadAgentConfig();
    const cfg = (store.agentData && store.agentData.configured) || { agent: 'auto' };
    store.selectedAgentDraft = cfg.agent || 'auto';
    el.agentProjectInput.value = cfg.project || '';
    el.agentSessionInput.value = cfg.session_id || '';
    setAgentModalError('');
    renderAgentModalOptions();
    el.agentModal.hidden = false;
  }

  function closeAgentModal() {
    el.agentModal.hidden = true;
    setAgentModalError('');
  }

  async function handlePickFolder() {
    setAgentModalError('');
    el.agentPickFolderBtn.disabled = true;
    try {
      const res = await apiRequest('/api/agent/pick-folder', { method: 'POST', json: {} });
      if (res && res.path) el.agentProjectInput.value = res.path;
    } catch (err) {
      setAgentModalError(err.message);
    } finally {
      el.agentPickFolderBtn.disabled = false;
    }
  }

  async function handleResetSession() {
    setAgentModalError('');
    try {
      const data = await apiRequest('/api/agent', {
        method: 'POST',
        json: { reset_session: true },
      });
      store.agentData = data;
      renderAgentSummary();
      if (!el.agentModal.hidden) renderAgentModalOptions();
      showToast('已重置连续会话，下次提交将开启新对话');
    } catch (err) {
      if (!el.agentModal.hidden) setAgentModalError(err.message);
      else showError(err.message);
    }
  }

  async function handleSaveAgentConfig(e) {
    e.preventDefault();
    setAgentModalError('');
    const agent = store.selectedAgentDraft;
    const isCli = ['claude', 'codex', 'gemini', 'pi', 'agy'].includes(agent);
    const project = el.agentProjectInput.value.trim();
    const sessionId = el.agentSessionInput.value.trim();

    if (isCli && !project) {
      setAgentModalError('请先填写或选择一个可信项目目录');
      el.agentProjectInput.focus();
      return;
    }

    el.agentSaveBtn.disabled = true;
    try {
      const data = await apiRequest('/api/agent', {
        method: 'POST',
        json: {
          agent,
          project: isCli ? project : null,
          session_id: isCli && sessionId ? sessionId : null,
          continue_existing: true,
        },
      });
      store.agentData = data;
      renderAgentSummary();
      closeAgentModal();
      showToast('已更新默认接收 Agent');
    } catch (err) {
      setAgentModalError(err.message);
    } finally {
      el.agentSaveBtn.disabled = false;
    }
  }

  async function handleWebLaunch(e) {
    e.preventDefault();
    const raw = (el.webUrlInput.value || '').trim();
    if (!raw) {
      el.webUrlInput.focus();
      return;
    }
    const url = /^https?:\/\//i.test(raw) ? raw : `http://${raw}`;
    clearError();
    el.webLaunchBtn.disabled = true;
    el.webLaunchBtn.textContent = '启动中…';
    try {
      const res = await apiRequest('/api/web/open', {
        method: 'POST',
        json: { url },
      });
      el.webUrlInput.value = '';
      showToast(`已打开交互批注窗口${res.agent ? `（接收：${res.agent}）` : ''}`);
      loadReviewsList();
    } catch (err) {
      showError(err.message);
    } finally {
      el.webLaunchBtn.disabled = false;
      el.webLaunchBtn.textContent = '打开';
    }
  }

  async function loadReviewById(id) {
    if (store.scope) id = store.scope;
    if (!id) {
      stopPolling();
      store.state = null;
      store.lastStateSignature = '';
      closeComposer();
      render();
      loadReviewsList();
      loadAgentConfig();
      return;
    }
    clearError();
    try {
      const data = await apiRequest(`/api/reviews/${encodeURIComponent(id)}`);
      setHashSilently(data.id);
      applyState(data);
    } catch (err) {
      showError(err.message);
    }
  }

  /* ---------------- Actions ---------------- */

  async function handleCreateComment(text) {
    if (!store.state || !store.draftBox) return;
    const trimmed = (text || '').trim();
    if (!trimmed) {
      el.composerError.textContent = '请先输入修改意见';
      el.composerError.hidden = false;
      el.commentInput.classList.add('is-invalid');
      el.commentInput.focus();
      return;
    }
    clearError();
    const prevIds = new Set((store.state.comments || []).map((c) => c.id));
    try {
      el.commentSaveBtn.disabled = true;
      const updated = await apiRequest(
        `/api/reviews/${encodeURIComponent(store.state.id)}/comments`,
        {
          method: 'POST',
          json: {
            version: Number(store.state.version),
            page: Number(store.currentPage),
            box: store.draftBox,
            text: trimmed,
          },
        }
      );
      closeComposer();
      const added = (updated.comments || []).find((c) => !prevIds.has(c.id));
      if (added) store.activeCommentId = added.id;
      store.commentsHiddenByUser = false;
      applyState(updated);
    } catch (err) {
      showError(err.message);
    } finally {
      el.commentSaveBtn.disabled = false;
    }
  }

  async function handleDeleteComment(commentId) {
    if (!store.state || !commentId) return;
    clearError();
    try {
      const updated = await apiRequest(
        `/api/reviews/${encodeURIComponent(store.state.id)}/comments/${encodeURIComponent(commentId)}`,
        { method: 'DELETE' }
      );
      if (store.activeCommentId === commentId) store.activeCommentId = null;
      applyState(updated);
    } catch (err) {
      showError(err.message);
    }
  }

  async function handleDeleteRecording(recId) {
    if (!store.state || !recId) return;
    clearError();
    try {
      const updated = await apiRequest(
        `/api/reviews/${encodeURIComponent(store.state.id)}/recordings/${encodeURIComponent(recId)}`,
        { method: 'DELETE' }
      );
      applyState(updated);
    } catch (err) {
      showError(err.message);
    }
  }

  async function handleSubmitBatch() {
    const s = store.state;
    if (s?.managed && !s.linked && s.status === 'submitted') {
      const prompt = `用 AgentReview 读取审阅 ${s.id} 的反馈，确认版本 ${s.version} 和批次 ${s.batch} 仍有效，仅处理 submitted 项，另存修改后的副本并带 batch 回传到原页面。`;
      try {
        await navigator.clipboard.writeText(prompt);
        showToast('已复制，粘贴到原 AI 对话即可继续');
      } catch { window.prompt('复制这段话到原 AI 对话', prompt); }
      return;
    }
    if (!store.state) return;
    if (store.state.delivery === 'uncertain' && canRetry(store.state) &&
        !confirm('无法确定上次是否送达。请先查看原对话，确认未收到后再重试。')) {
      return;
    }
    clearError();
    try {
      el.submitBatchBtn.disabled = true;
      const updated = await apiRequest(
        `/api/reviews/${encodeURIComponent(store.state.id)}/submit`,
        {
          method: 'POST',
          json: {
            version: Number(store.state.version),
            notify: Boolean(store.state.linked),
            retry: canRetry(store.state) ? store.state.batch : null,
          },
        }
      );
      store.awaitingRevision = true;
      applyState(updated);
      if (canRetry(updated)) {
        showError(updated.delivery === 'blocked'
          ? '已保存。请先确认原对话没有待回答问题，再点击重试。'
          : '送达状态未知，请检查原对话后决定是否重试。');
      } else {
        showToast(updated.delivery === 'queued' ? '已排队，等待处理' : updated.delivery === 'launched' ? '已请求打开终端，请在那里确认' : updated.linked ? '已发给 AI，完成后会自动刷新' : '意见已保存。若 AI 未在等待，点击「复制给 AI」回到对话继续。');
      }
    } catch (err) {
      showError(err.message);
    } finally {
      renderHeader();
    }
  }

  /* ---------------- Save Current Page PNG ---------------- */

  async function saveCurrentPagePng() {
    if (!store.state) return;
    try {
      const res = await fetch(pageImageUrl(store.state.id, store.state.version, store.currentPage));
      if (!res.ok) throw new Error('无法导出当前页图片');
      const blob = await res.blob();
      const base = (store.state.name || 'page').replace(/\.[^.]+$/, '');
      downloadBlob(blob, `${base}-p${store.currentPage}.png`);
      showToast('已保存当前页图片');
    } catch (err) {
      showError(err.message);
    }
  }

  /* ---------------- Recording Tool (Canvas + Live Pointer, Laser & Optional Voice) ---------------- */

  function startRecording() {
    if (!store.state || store.state.status === 'transferred' || store.recording) return;
    if (typeof MediaRecorder === 'undefined' || !HTMLCanvasElement.prototype.captureStream) {
      showError('当前浏览器不支持录制功能');
      return;
    }
    clearError();
    closeComposer();
    setHoveredElement(null);

    const width = 1280;
    const height = 720;
    const recCanvas = document.createElement('canvas');
    recCanvas.width = width;
    recCanvas.height = height;
    const ctx = recCanvas.getContext('2d');

    const mimeCandidates = ['video/webm;codecs=vp9', 'video/webm;codecs=vp8', 'video/webm'];
    const mimeType = mimeCandidates.find((m) => MediaRecorder.isTypeSupported(m)) || '';
    const stream = recCanvas.captureStream(20);
    const recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);

    const session = {
      recorder,
      stream,
      canvas: recCanvas,
      ctx,
      mimeType: mimeType || 'video/webm',
      chunks: [],
      keyframes: [],
      startedAt: Date.now(),
      startPage: store.currentPage,
      pointer: null,
      ripples: [],
      strokes: [],
      activeStroke: null,
      recognition: null,
      voiceActive: false,
      transcriptFinal: '',
      transcriptInterim: '',
      timerId: null,
      rafId: null,
      lastKfAt: 0,
    };

    recorder.ondataavailable = (e) => {
      if (e.data && e.data.size > 0) session.chunks.push(e.data);
    };

    recorder.onstop = () => {
      stream.getTracks().forEach((t) => t.stop());
      const durationMs = Date.now() - session.startedAt;
      const blob = new Blob(session.chunks, { type: session.mimeType });
      const transcript = `${session.transcriptFinal} ${session.transcriptInterim}`.trim();
      openRecordingModal(blob, session.mimeType, durationMs, session.startPage, session.keyframes, transcript);
    };

    function drawFrame() {
      if (!store.recording) return;
      const now = Date.now();
      ctx.fillStyle = '#f2f3f6';
      ctx.fillRect(0, 0, width, height);

      const img = el.pageImage;
      let drawX = 0;
      let drawY = 0;
      let drawW = width;
      let drawH = height;

      if (img.complete && img.naturalWidth > 0) {
        const vpRect = el.canvasViewport.getBoundingClientRect();
        const stRect = el.pageStage.getBoundingClientRect();

        // Capture the visible slice of the document (handles long images & zoomed views cleanly!)
        const visLeft = Math.max(stRect.left, vpRect.left);
        const visTop = Math.max(stRect.top, vpRect.top);
        const visRight = Math.min(stRect.right, vpRect.right);
        const visBottom = Math.min(stRect.bottom, vpRect.bottom);
        const visW = Math.max(1, visRight - visLeft);
        const visH = Math.max(1, visBottom - visTop);

        const sx = ((visLeft - stRect.left) / Math.max(1, stRect.width)) * img.naturalWidth;
        const sy = ((visTop - stRect.top) / Math.max(1, stRect.height)) * img.naturalHeight;
        const sw = (visW / Math.max(1, stRect.width)) * img.naturalWidth;
        const sh = (visH / Math.max(1, stRect.height)) * img.naturalHeight;

        const scale = Math.min((width - 40) / visW, (height - 40) / visH);
        drawW = Math.round(visW * scale);
        drawH = Math.round(visH * scale);
        drawX = Math.round((width - drawW) / 2);
        drawY = Math.round((height - drawH) / 2);

        ctx.fillStyle = '#ffffff';
        ctx.fillRect(drawX, drawY, drawW, drawH);
        ctx.drawImage(img, sx, sy, sw, sh, drawX, drawY, drawW, drawH);

        // Map page-normalized coords -> recording canvas coords
        const mapPt = (nx, ny) => {
          const px = stRect.left + nx * stRect.width;
          const py = stRect.top + ny * stRect.height;
          return [
            drawX + ((px - visLeft) / visW) * drawW,
            drawY + ((py - visTop) / visH) * drawH,
          ];
        };

        // Draw laser strokes (fade out after 3s)
        session.strokes = session.strokes.filter((s) => now - s.t < 3200 || s === session.activeStroke);
        for (const stroke of session.strokes) {
          if (stroke.points.length < 2) continue;
          const age = stroke === session.activeStroke ? 0 : (now - stroke.t) / 3200;
          ctx.save();
          ctx.strokeStyle = `rgba(220, 38, 38, ${(1 - age) * 0.9})`;
          ctx.lineWidth = 4;
          ctx.lineCap = 'round';
          ctx.lineJoin = 'round';
          ctx.beginPath();
          stroke.points.forEach(([nx, ny], i) => {
            const [cx, cy] = mapPt(nx, ny);
            if (i === 0) ctx.moveTo(cx, cy);
            else ctx.lineTo(cx, cy);
          });
          ctx.stroke();
          ctx.restore();
        }

        // Draw click ripples
        session.ripples = session.ripples.filter((r) => now - r.t < 700);
        for (const rip of session.ripples) {
          const p = (now - rip.t) / 700;
          const [cx, cy] = mapPt(rip.x, rip.y);
          ctx.save();
          ctx.strokeStyle = `rgba(220, 38, 38, ${(1 - p) * 0.9})`;
          ctx.lineWidth = 3;
          ctx.beginPath();
          ctx.arc(cx, cy, 8 + p * 26, 0, Math.PI * 2);
          ctx.stroke();
          ctx.restore();
        }

        // Draw live pointer dot
        if (session.pointer) {
          const [cx, cy] = mapPt(session.pointer.x, session.pointer.y);
          ctx.save();
          ctx.fillStyle = 'rgba(220, 38, 38, 0.92)';
          ctx.strokeStyle = '#ffffff';
          ctx.lineWidth = 2.5;
          ctx.beginPath();
          ctx.arc(cx, cy, 7, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();
          ctx.restore();
        }
      }

      // Page number badge in corner of recording
      ctx.fillStyle = 'rgba(24, 24, 27, 0.78)';
      ctx.fillRect(14, 14, 96, 26);
      ctx.fillStyle = '#ffffff';
      ctx.font = '600 13px -apple-system, sans-serif';
      ctx.fillText(`第 ${store.currentPage} 页`, 26, 32);

      renderLaserCanvas(session, now);
      session.rafId = requestAnimationFrame(drawFrame);
    }

    store.recording = session;
    el.app.dataset.recording = 'true';
    el.recordBtn.classList.add('is-recording');
    el.recordBtn.setAttribute('aria-pressed', 'true');
    el.recordBtnLabel.textContent = '00:00';
    el.recordingBar.hidden = false;
    el.recordingLiveTranscript.hidden = true;
    el.recordingLiveTranscript.textContent = '';
    el.recordingVoiceBtn.setAttribute('aria-pressed', 'false');
    el.recordingVoiceLabel.textContent = '语音解说';
    el.laserLayer.hidden = false;

    recorder.start(250);
    session.rafId = requestAnimationFrame(drawFrame);
    setTimeout(() => captureRecordingKeyframe(session), 180);

    session.timerId = setInterval(() => {
      if (!store.recording) return;
      const elapsed = Date.now() - session.startedAt;
      el.recordBtnLabel.textContent = formatDuration(elapsed);
      if (elapsed >= 90_000) stopRecording();
    }, 500);
  }

  function renderLaserCanvas(session, now) {
    const canvas = el.laserLayer;
    const rect = el.pageStage.getBoundingClientRect();
    const w = Math.max(1, Math.round(rect.width));
    const h = Math.max(1, Math.round(rect.height));
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
    }
    const ctx = canvas.getContext('2d');
    ctx.clearRect(0, 0, w, h);

    for (const stroke of session.strokes) {
      if (stroke.points.length < 2) continue;
      const age = stroke === session.activeStroke ? 0 : (now - stroke.t) / 3200;
      ctx.strokeStyle = `rgba(220, 38, 38, ${Math.max(0, (1 - age) * 0.9)})`;
      ctx.lineWidth = 3;
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      ctx.beginPath();
      stroke.points.forEach(([nx, ny], i) => {
        if (i === 0) ctx.moveTo(nx * w, ny * h);
        else ctx.lineTo(nx * w, ny * h);
      });
      ctx.stroke();
    }

    for (const rip of session.ripples) {
      const p = (now - rip.t) / 700;
      ctx.strokeStyle = `rgba(220, 38, 38, ${Math.max(0, (1 - p) * 0.9)})`;
      ctx.lineWidth = 2.5;
      ctx.beginPath();
      ctx.arc(rip.x * w, rip.y * h, 6 + p * 20, 0, Math.PI * 2);
      ctx.stroke();
    }
  }

  function captureRecordingKeyframe(session) {
    if (!session || session.keyframes.length >= 6) return;
    const now = Date.now();
    if (now - session.lastKfAt < 450) return;
    session.lastKfAt = now;
    session.canvas.toBlob((blob) => {
      if (blob && session.keyframes.length < 6) {
        session.keyframes.push(blob);
      }
    }, 'image/png');
  }

  function stopVoiceRecognition(session) {
    if (!session) return;
    session.voiceActive = false;
    if (session.recognition) {
      try { session.recognition.stop(); } catch { /* ignore */ }
      session.recognition = null;
    }
    el.recordingVoiceBtn.setAttribute('aria-pressed', 'false');
    el.recordingVoiceLabel.textContent = '语音解说';
  }

  function toggleRecordingVoice() {
    const session = store.recording;
    if (!session) return;
    if (session.voiceActive) {
      stopVoiceRecognition(session);
      return;
    }
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) {
      showToast('当前浏览器不支持实时语音转文字，录完可直接输入说明');
      return;
    }
    try {
      if (!confirm('语音转文字可能由浏览器发送音频到在线服务。敏感内容请改用文字。继续开启？')) return;
      const rec = new SpeechRec();
      rec.lang = 'zh-CN';
      rec.continuous = true;
      rec.interimResults = true;
      rec.onresult = (event) => {
        let fin = session.transcriptFinal;
        let interim = '';
        for (let i = event.resultIndex; i < event.results.length; i += 1) {
          const text = event.results[i][0].transcript;
          if (event.results[i].isFinal) fin = `${fin} ${text}`.trim();
          else interim += text;
        }
        session.transcriptFinal = fin;
        session.transcriptInterim = interim;
        const preview = `${fin} ${interim}`.trim();
        if (preview) {
          el.recordingLiveTranscript.textContent = preview;
          el.recordingLiveTranscript.hidden = false;
        }
      };
      rec.onerror = () => {
        stopVoiceRecognition(session);
        showToast('未能获取麦克风语音权限，可录完后直接填写说明');
      };
      rec.onend = () => {
        if (store.recording === session && session.voiceActive) {
          try { rec.start(); } catch { stopVoiceRecognition(session); }
        }
      };
      rec.start();
      session.recognition = rec;
      session.voiceActive = true;
      el.recordingVoiceBtn.setAttribute('aria-pressed', 'true');
      el.recordingVoiceLabel.textContent = '语音已开启';
    } catch {
      showToast('未能启动语音转文字，可录完后直接填写说明');
    }
  }

  function stopRecording() {
    const session = store.recording;
    if (!session) return;
    stopVoiceRecognition(session);
    captureRecordingKeyframe(session);
    store.recording = null;

    if (session.timerId) clearInterval(session.timerId);
    if (session.rafId) cancelAnimationFrame(session.rafId);

    el.app.dataset.recording = 'false';
    el.recordBtn.classList.remove('is-recording');
    el.recordBtn.setAttribute('aria-pressed', 'false');
    el.recordBtnLabel.textContent = '录制';
    el.recordingBar.hidden = true;
    el.laserLayer.hidden = true;

    if (session.recorder.state !== 'inactive') {
      session.recorder.stop();
    }
  }

  function openRecordingModal(blob, mime, durationMs, page, keyframes, transcript = '') {
    if (store.pendingRecording && store.pendingRecording.url) {
      URL.revokeObjectURL(store.pendingRecording.url);
    }
    const url = URL.createObjectURL(blob);
    store.pendingRecording = { blob, url, mime, durationMs, page, keyframes, transcript };
    el.recordingPreviewVideo.src = url;
    el.recordingNoteInput.value = transcript || '';
    el.recordingModal.hidden = false;
    requestAnimationFrame(() => el.recordingNoteInput.focus());
  }

  function closeRecordingModal() {
    el.recordingModal.hidden = true;
    el.recordingPreviewVideo.pause();
    el.recordingPreviewVideo.removeAttribute('src');
    if (store.pendingRecording && store.pendingRecording.url) {
      URL.revokeObjectURL(store.pendingRecording.url);
    }
    store.pendingRecording = null;
  }

  async function savePendingRecording() {
    if (!store.state || !store.pendingRecording) return;
    clearError();
    const rec = store.pendingRecording;
    const fd = new FormData();
    fd.append('file', rec.blob, 'recording.webm');
    fd.append('version', String(store.state.version));
    fd.append('page', String(rec.page || store.currentPage));
    fd.append('duration_ms', String(rec.durationMs || 0));
    fd.append('note', el.recordingNoteInput.value.trim());
    fd.append('transcript', (rec.transcript || '').trim());
    (rec.keyframes || []).forEach((kf, i) => {
      fd.append('keyframes', kf, `kf-${i}.png`);
    });
    try {
      el.recordingSaveBtn.disabled = true;
      const updated = await apiRequest(
        `/api/reviews/${encodeURIComponent(store.state.id)}/recordings`,
        { method: 'POST', body: fd }
      );
      closeRecordingModal();
      store.commentsHiddenByUser = false;
      applyState(updated);
      showToast('已加入待发列表');
    } catch (err) {
      showError(err.message);
    } finally {
      el.recordingSaveBtn.disabled = false;
    }
  }

  /* ---------------- Rendering ---------------- */

  function renderReviewSwitcher() {
    const activeId = store.state ? store.state.id : '';
    el.reviewSelect.innerHTML = '';

    const placeholder = document.createElement('option');
    placeholder.value = '';
    placeholder.textContent = store.reviews.length > 0 ? '切换文件…' : '暂无文件';
    el.reviewSelect.appendChild(placeholder);

    for (const item of store.reviews) {
      const opt = document.createElement('option');
      opt.value = item.id;
      opt.textContent = item.name;
      if (item.id === activeId) opt.selected = true;
      el.reviewSelect.appendChild(opt);
    }
    if (!activeId) el.reviewSelect.value = '';
  }

  function renderRecentReviews() {
    const items = store.allReviews.length > 0 ? store.allReviews : store.reviews;
    if (items.length === 0) {
      el.recentReviewsSection.hidden = true;
      return;
    }
    el.recentReviewsSection.hidden = false;
    el.recentReviewsCount.textContent = String(items.length);
    el.recentReviewsList.innerHTML = '';

    const kindLabels = { document: '文档', web: '网页', desktop: '桌面' };
    for (const item of items) {
      const kind = item.kind || 'document';
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'recent-review-item';

      const left = document.createElement('div');
      left.className = 'recent-review-left';

      const kindPill = document.createElement('span');
      kindPill.className = `recent-kind-pill is-${kind}`;
      kindPill.textContent = kindLabels[kind] || '文档';

      const nameSpan = document.createElement('span');
      nameSpan.className = 'recent-review-name';
      nameSpan.textContent = item.name;
      left.append(kindPill, nameSpan);

      const meta = document.createElement('div');
      meta.className = 'recent-review-meta';
      if (item.agent) {
        const agentTag = document.createElement('span');
        agentTag.className = 'recent-agent-tag';
        agentTag.textContent = item.agent;
        meta.appendChild(agentTag);
      }
      if (Number(item.count) > 0) {
        const countTag = document.createElement('span');
        countTag.textContent = `${item.count} 条`;
        meta.appendChild(countTag);
      }

      btn.append(left, meta);
      btn.addEventListener('click', () => {
        if (kind === 'document' || Number(item.count) > 0) {
          window.location.hash = `#${encodeURIComponent(item.id)}`;
        } else {
          showToast('该会话暂无批注截图');
        }
      });
      el.recentReviewsList.appendChild(btn);
    }
  }

  function renderHeader() {
    renderReviewSwitcher();
    const state = store.state;
    if (!state) {
      el.app.dataset.reviewStatus = 'none';
      el.reviewSwitcherWrap.hidden = true;
      el.reviewStatusBadge.hidden = true;
      el.reviewActions.hidden = true;
      return;
    }

    el.app.dataset.reviewStatus = state.status || 'draft';
    el.reviewSwitcherWrap.hidden = Boolean(store.scope);
    const transferred = state.status === 'transferred';
    el.reviewActions.hidden = transferred;
    el.recordBtn.disabled = transferred;
    if (transferred) {
      el.reviewStatusBadge.hidden = false;
      el.reviewStatusBadge.dataset.status = 'readonly';
      el.reviewStatusBadge.textContent = '已转交 · 此页只读';
      el.submitBatchBtn.hidden = true;
      return;
    }

    const activeComments = getActiveComments(state);
    const activeRecordings = getActiveRecordings(state);
    const openCount =
      activeComments.filter((c) => c.status === 'open').length +
      activeRecordings.filter((r) => r.status === 'open').length;
    const totalActive = activeComments.length + activeRecordings.length;

    // Show status badge ONLY when AI is working or send had an issue
    if (canRetry(state)) {
      el.reviewStatusBadge.dataset.status = 'error';
      el.reviewStatusBadge.textContent = state.delivery === 'blocked' ? '暂未发出' : '请确认对话';
      el.reviewStatusBadge.hidden = false;
    } else if (state.status === 'submitted' && openCount === 0) {
      el.reviewStatusBadge.dataset.status = 'submitted';
      const pending = activeComments.concat(activeRecordings);
      el.reviewStatusBadge.textContent = pending.some((c) => c.progress === 'question') ? '等你回复'
        : state.lease?.worker ? state.lease.worker + ' 已领取'
        : state.tracked_batch ? '等待重新领取'
        : state.delivery === 'queued' ? '已排队' : state.delivery === 'launched' ? '请查看终端' : state.linked ? '已发出' : '等待 AI 更新';
      el.reviewStatusBadge.hidden = false;
    } else {
      el.reviewStatusBadge.hidden = true;
    }

    // Hero submit button: visible only when user has items to send or is waiting
    const showSubmit = canRetry(state) || openCount > 0 || state.status === 'submitted';
    el.submitBatchBtn.hidden = !showSubmit;
    if (state.linked) {
      el.submitBatchLabel.textContent = canRetry(state)
        ? '重试发送'
        : openCount > 0
          ? `发给 ${state.agent||"AI"} 修改 (${openCount})`
          : '等待 AI 修改';
    } else {
      el.submitBatchLabel.textContent = openCount > 0
        ? `提交意见 (${openCount})`
        : '等待 AI 更新';
    }
    if (state.managed && !state.linked && state.status === 'submitted') {
      el.reviewStatusBadge.textContent = '已提交';
      el.submitBatchLabel.textContent = '复制给 AI';
      el.submitBatchBtn.disabled = false;
      return;
    }
    el.submitBatchBtn.disabled = (!canRetry(state) && openCount === 0) || state.delivery === 'sending';

    el.toggleCommentsMenuBtn.hidden = totalActive === 0;
    el.toggleCommentsMenuLabel.textContent = store.commentsHiddenByUser ? '显示批注栏' : '隐藏批注栏';
  }

  function renderThumbnails() {
    const state = store.state;
    if (!state) return;
    const totalPages = Math.max(1, Number(getLatestVerObj(state).pages) || 1);
    const activeComments = getActiveComments(state);

    const hideThumbs = totalPages <= 1;
    el.workspace.classList.toggle('thumbs-hidden', hideThumbs);
    el.thumbnailsPanel.hidden = hideThumbs;
    if (hideThumbs) return;

    const renderKey = `${state.id}:${state.version}:${totalPages}`;
    if (store.thumbsRenderKey !== renderKey) {
      store.thumbsRenderKey = renderKey;
      el.thumbnailsList.innerHTML = '';

      for (let p = 1; p <= totalPages; p += 1) {
        const item = document.createElement('button');
        item.type = 'button';
        item.className = 'thumb-item';
        item.dataset.page = String(p);

        const wrap = document.createElement('div');
        wrap.className = 'thumb-preview-wrap';
        const img = document.createElement('img');
        img.className = 'thumb-img';
        img.loading = 'lazy';
        img.alt = `第 ${p} 页`;
        img.src = pageImageUrl(state.id, state.version, p);
        wrap.appendChild(img);

        const meta = document.createElement('div');
        meta.className = 'thumb-meta';
        const num = document.createElement('span');
        num.className = 'thumb-page-num';
        num.textContent = String(p);
        const badge = document.createElement('span');
        badge.className = 'thumb-badges';
        meta.append(num, badge);

        item.append(wrap, meta);
        item.addEventListener('click', () => {
          if (store.currentPage !== p) {
            store.currentPage = p;
            closeComposer();
            render();
            if (store.recording) setTimeout(() => captureRecordingKeyframe(store.recording), 160);
          }
        });
        el.thumbnailsList.appendChild(item);
      }
    }

    Array.from(el.thumbnailsList.children).forEach((item) => {
      const p = Number(item.dataset.page);
      const count = activeComments.filter((c) => Number(c.page) === p).length;
      item.classList.toggle('active', p === store.currentPage);
      const badgeWrap = item.querySelector('.thumb-badges');
      if (!badgeWrap) return;
      badgeWrap.innerHTML = '';
      if (count > 0) {
        const cBadge = document.createElement('span');
        cBadge.className = 'thumb-comment-count';
        cBadge.textContent = String(count);
        badgeWrap.appendChild(cBadge);
      }
    });
  }

  function applyZoomToStage() {
    if (store.zoom === 'fit') {
      el.zoomLevel.textContent = '适应';
      el.pageStage.style.width = `${BASE_STAGE_WIDTH}px`;
      el.pageStage.style.maxWidth = '100%';
    } else {
      const pct = Math.round(store.zoom * 100);
      el.zoomLevel.textContent = `${pct}%`;
      el.pageStage.style.width = `${Math.round(BASE_STAGE_WIDTH * store.zoom)}px`;
      el.pageStage.style.maxWidth = 'none';
    }
  }

  function syncLongPageLayout() {
    const img = el.pageImage;
    if (!img.complete || img.naturalWidth <= 0) return;
    const isLong = img.naturalHeight / img.naturalWidth > 1.6;
    el.stageRow.classList.toggle('is-long-page', isLong);
  }

  function renderCanvasGuide() {
    if (!store.state || store.recording || store.draftBox) {
      el.canvasGuidePill.hidden = true;
      return;
    }
    const totalActive = getActiveComments(store.state).length + getActiveRecordings(store.state).length;
    el.canvasGuidePill.textContent = '点击或框选页面，标出想改的地方';
    el.canvasGuidePill.hidden = totalActive > 0;
  }

  function renderCanvas() {
    const state = store.state;
    if (!state) return;

    const totalPages = Math.max(1, Number(getLatestVerObj(state).pages) || 1);
    const multiPage = totalPages > 1;
    el.pageNav.hidden = !multiPage;
    el.dockSepPages.hidden = !multiPage;
    el.pageIndicator.textContent = `${store.currentPage} / ${totalPages}`;
    el.prevPageBtn.disabled = store.currentPage <= 1;
    el.nextPageBtn.disabled = store.currentPage >= totalPages;

    applyZoomToStage();
    renderCanvasGuide();
    setHoveredElement(null);
    ensurePageElements();

    const targetSrc = pageImageUrl(state.id, state.version, store.currentPage);
    if (el.pageImage.getAttribute('src') !== targetSrc) {
      el.pageStage.classList.add('is-loading');
      el.pageImage.src = targetSrc;
    } else {
      syncLongPageLayout();
    }

    // Active round comment boxes on this page
    Array.from(el.commentsLayer.querySelectorAll('.comment-box')).forEach((n) => n.remove());
    const activeComments = getActiveComments(state);
    activeComments.forEach((c, idx) => {
      if (Number(c.page) !== store.currentPage) return;
      const boxEl = document.createElement('div');
      boxEl.className = 'comment-box';
      if (c.id === store.activeCommentId) boxEl.classList.add('active');
      boxEl.dataset.commentId = c.id;
      boxEl.dataset.status = c.status;
      applyBoxStyles(boxEl, c.box);

      const pin = document.createElement('span');
      pin.className = 'comment-pin';
      pin.textContent = String(idx + 1);
      boxEl.appendChild(pin);

      boxEl.addEventListener('click', (e) => {
        e.stopPropagation();
        selectComment(c.id, { scrollCard: true });
      });

      el.commentsLayer.appendChild(boxEl);
    });

    if (store.draftBox) {
      el.draftBox.hidden = false;
      applyBoxStyles(el.draftBox, store.draftBox);
    } else {
      el.draftBox.hidden = true;
    }
  }

  // Draft replies stay in memory, keyed by question. A refresh or a new
  // question cannot silently attach an earlier answer to the wrong item.
  const replyDrafts = new Map();
  const progressLabels = {
    received: '已收到', working: '处理中', ready: '已处理', failed: '需要跟进', question: '等你回复',
  };
  function appendDiscussion(card, item, state) {
    const messages = item.thread || [];
    if (messages.length) {
      const discussion = document.createElement('details');
      discussion.className = 'comment-thread';
      discussion.open = item.progress === 'question';
      const summary = document.createElement('summary');
      summary.textContent = '讨论 (' + messages.length + ')';
      discussion.append(summary);
      for (const row of messages) {
        const message = document.createElement('p');
        const actor = document.createElement('strong');
        actor.textContent = (row.actor || 'Agent') + '  ';
        message.append(actor, document.createTextNode(row.message || ''));
        discussion.append(message);
      }
      discussion.addEventListener('click', (e) => e.stopPropagation());
      card.append(discussion);
    }
    if (item.progress !== 'question' || item.status !== 'submitted') return;
    const expected = messages.at(-1)?.seq || 0;
    const draftKey = [state.id, item.id, expected].join('/');
    const form = document.createElement('form');
    form.className = 'answer-form';
    const field = document.createElement('textarea');
    field.placeholder = '在这条反馈下回复…';
    field.setAttribute('aria-label', '回复处理者的问题');
    field.value = replyDrafts.get(draftKey) || '';
    field.maxLength = 2000;
    field.rows = 2;
    field.addEventListener('input', () => {
      if (!field.value) replyDrafts.delete(draftKey);
      else replyDrafts.set(draftKey, field.value);
    });
    const save = document.createElement('button');
    save.type = 'submit';
    save.className = 'btn btn-primary btn-xs';
    save.textContent = '保存回复';
    form.append(field, save);
    form.addEventListener('click', (e) => e.stopPropagation());
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (save.disabled || !field.value.trim()) return field.focus();
      save.disabled = true;
      field.readOnly = true;
      try {
        await apiRequest('/api/reviews/' + state.id + '/answers/' + item.id, {
          method: 'POST', json: { message: field.value, expected },
        });
        replyDrafts.delete(draftKey);
        if (store.state?.id === state.id) await loadReviewById(state.id);
        showToast('回复已保存，处理者下次读取即可看到');
      } catch (error) {
        showError(error.message);
        field.readOnly = false;
        save.disabled = false;
      }
    });
    card.append(form);
  }

  function renderSidebar() {
    const state = store.state;
    if (!state) return;

    const activeComments = getActiveComments(state);
    const activeRecordings = getActiveRecordings(state);
    const total = activeComments.length + activeRecordings.length;

    const hidePanel = total === 0 || store.commentsHiddenByUser;
    el.workspace.classList.toggle('comments-hidden', hidePanel);
    el.commentsPanel.hidden = hidePanel;
    if (hidePanel) return;

    el.commentsTotalBadge.textContent = String(total);
    el.commentsList.innerHTML = '';

    const multiPage = Math.max(1, Number(getLatestVerObj(state).pages) || 1) > 1;

    activeComments.forEach((comment, idx) => {
      const card = document.createElement('article');
      card.className = 'comment-card';
      if (comment.id === store.activeCommentId) card.classList.add('active');
      card.dataset.commentId = comment.id;
      card.dataset.status = comment.status;

      const header = document.createElement('div');
      header.className = 'comment-card-header';

      const metaLeft = document.createElement('div');
      metaLeft.className = 'comment-meta-left';

      const idxBadge = document.createElement('span');
      idxBadge.className = 'comment-index';
      idxBadge.textContent = String(idx + 1);
      metaLeft.append(idxBadge);

      if (multiPage) {
        const pageTag = document.createElement('span');
        pageTag.className = 'comment-page-tag';
        pageTag.textContent = `第 ${comment.page} 页`;
        metaLeft.append(pageTag);
      }

      header.append(metaLeft);

      if (comment.status === 'open') {
        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'comment-delete-btn';
        delBtn.title = '删除这条批注';
        delBtn.setAttribute('aria-label', '删除批注');
        delBtn.textContent = '×';
        delBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          handleDeleteComment(comment.id);
        });
        header.append(delBtn);
      } else {
        const sent = document.createElement('span');
        sent.className = 'comment-sent-tag';
        sent.textContent = progressLabels[comment.progress] || '已发送';
        header.append(sent);
      }

      const textP = document.createElement('p');
      textP.className = 'comment-text';
      textP.textContent = comment.text || '';

      card.append(header, textP);
      appendDiscussion(card, comment, state);
      card.addEventListener('click', () => {
        selectComment(comment.id, { navigatePage: true, scrollCanvas: true });
      });
      el.commentsList.appendChild(card);
    });

    activeRecordings.forEach((rec) => {
      const card = document.createElement('article');
      card.className = 'comment-card';
      card.dataset.recordingId = rec.id;

      const header = document.createElement('div');
      header.className = 'comment-card-header';

      const metaLeft = document.createElement('div');
      metaLeft.className = 'comment-meta-left';

      const badge = document.createElement('span');
      badge.className = 'comment-index is-rec';
      badge.textContent = '录';
      metaLeft.append(badge);

      const durTag = document.createElement('span');
      durTag.className = 'comment-page-tag';
      durTag.textContent = `录制 ${formatDuration(rec.duration_ms)}`;
      metaLeft.append(durTag);

      header.append(metaLeft);

      if (rec.status === 'open') {
        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'comment-delete-btn';
        delBtn.title = '删除录制';
        delBtn.setAttribute('aria-label', '删除录制');
        delBtn.textContent = '×';
        delBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          handleDeleteRecording(rec.id);
        });
        header.append(delBtn);
      } else {
        const sent = document.createElement('span');
        sent.className = 'comment-sent-tag';
        sent.textContent = progressLabels[rec.progress] || '已发送';
        header.append(sent);
      }

      const video = document.createElement('video');
      video.className = 'recording-card-video';
      video.controls = true;
      video.playsInline = true;
      video.preload = 'metadata';
      video.src = tabEndpoint(`/api/reviews/${encodeURIComponent(state.id)}/recordings/${encodeURIComponent(rec.id)}`);
      video.addEventListener('click', (e) => e.stopPropagation());

      card.append(header, video);
      const descText = rec.note || rec.transcript;
      if (descText) {
        const noteP = document.createElement('p');
        noteP.className = 'comment-text';
        noteP.textContent = descText;
        card.append(noteP);
      }
      appendDiscussion(card, rec, state);
      el.commentsList.appendChild(card);
    });
  }

  function render() {
    renderHeader();
    if (!store.state) {
      el.emptyState.hidden = false;
      el.workspace.hidden = true;
      renderRecentReviews();
      return;
    }
    el.emptyState.hidden = true;
    el.workspace.hidden = false;
    renderThumbnails();
    renderCanvas();
    renderSidebar();
  }

  /* ---------------- Selection & Composer ---------------- */

  function selectComment(commentId, opts = {}) {
    if (!store.state) return;
    const target = getActiveComments(store.state).find((c) => c.id === commentId);
    if (!target) return;

    store.activeCommentId = commentId;
    if (opts.navigatePage && Number(target.page) !== store.currentPage) {
      store.currentPage = Number(target.page) || 1;
      closeComposer();
    }
    render();

    if (opts.scrollCard) {
      store.commentsHiddenByUser = false;
      renderSidebar();
      requestAnimationFrame(() => {
        const card = el.commentsList.querySelector(`.comment-card[data-comment-id="${CSS.escape(commentId)}"]`);
        if (card) card.scrollIntoView({ behavior: 'auto', block: 'nearest' });
      });
    }
    if (opts.scrollCanvas) {
      requestAnimationFrame(() => {
        const boxEl = el.commentsLayer.querySelector(`.comment-box[data-comment-id="${CSS.escape(commentId)}"]`);
        if (boxEl) boxEl.scrollIntoView({ behavior: 'auto', block: 'center', inline: 'center' });
      });
    }
  }

  function openComposerForBox(box, label = '') {
    if (store.state?.status === 'transferred') return;
    setHoveredElement(null);
    store.draftBox = box;
    el.draftBox.hidden = false;
    applyBoxStyles(el.draftBox, box);
    renderCanvasGuide();

    const [x, y, , h] = box;
    el.composerCoords.textContent = label || `第 ${store.currentPage} 页`;
    el.commentComposer.hidden = false;

    const stage = el.pageStage.getBoundingClientRect();
    const viewport = el.canvasViewport.getBoundingClientRect();
    const editor = el.commentComposer;

    function pos(start, end, size, preferred) {
      if (end - start <= size + 16) return start + Math.max(4, (end - start - size) / 2);
      return Math.max(start + 8, Math.min(preferred, end - size - 8));
    }

    const safeBottom = viewport.bottom - 54;
    const left = pos(viewport.left, viewport.right, editor.offsetWidth, stage.left + x * stage.width);
    const below = stage.top + (y + h) * stage.height + 8;
    const above = stage.top + y * stage.height - editor.offsetHeight - 8;
    const top = pos(viewport.top, safeBottom, editor.offsetHeight,
      below + editor.offsetHeight + 8 <= safeBottom ? below : above);

    editor.style.left = `${left - stage.left}px`;
    editor.style.top = `${top - stage.top}px`;

    el.commentInput.value = '';
    el.commentInput.classList.remove('is-invalid');
    el.composerError.textContent = '';
    el.composerError.hidden = true;
    requestAnimationFrame(() => el.commentInput.focus());
  }

  function closeComposer() {
    store.draftBox = null;
    el.draftBox.hidden = true;
    el.commentComposer.hidden = true;
    el.commentInput.value = '';
    el.commentInput.classList.remove('is-invalid');
    el.composerError.textContent = '';
    el.composerError.hidden = true;
    renderCanvasGuide();
  }

  /* ---------------- Pointer Interaction ---------------- */

  function bindCanvasInteraction() {
    let dragSession = null;

    function getNormPoint(clientX, clientY) {
      const rect = el.pageStage.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return null;
      return {
        x: clamp01((clientX - rect.left) / rect.width),
        y: clamp01((clientY - rect.top) / rect.height),
      };
    }

    el.pageOverlay.addEventListener('pointermove', (e) => {
      const pt = getNormPoint(e.clientX, e.clientY);
      if (store.recording) {
        if (pt) {
          store.recording.pointer = pt;
          if (store.recording.activeStroke) {
            store.recording.activeStroke.points.push([pt.x, pt.y]);
          }
        }
        return;
      }
      if (!store.state || dragSession || store.draftBox) {
        setHoveredElement(null);
        return;
      }
      setHoveredElement(pt ? pickElementAt(pt.x, pt.y) : null);
    });

    el.pageOverlay.addEventListener('pointerleave', () => {
      if (!dragSession) setHoveredElement(null);
    });

    el.pageOverlay.addEventListener('pointerdown', (e) => {
      if (e.button !== 0 || !store.state || store.state.status === 'transferred') return;
      e.preventDefault();
      const pt = getNormPoint(e.clientX, e.clientY);
      if (!pt) return;

      // During active recording: draw live red laser pointer & ripple!
      if (store.recording) {
        store.recording.pointer = pt;
        store.recording.ripples.push({ x: pt.x, y: pt.y, t: Date.now() });
        const stroke = { points: [[pt.x, pt.y]], t: Date.now() };
        store.recording.strokes.push(stroke);
        store.recording.activeStroke = stroke;
        captureRecordingKeyframe(store.recording);
        return;
      }

      dragSession = {
        startClientX: e.clientX,
        startClientY: e.clientY,
        startX: pt.x,
        startY: pt.y,
        hovered: pickElementAt(pt.x, pt.y),
        dragging: false,
      };
    });

    window.addEventListener('pointermove', (e) => {
      if (!dragSession) return;
      const dx = Math.abs(e.clientX - dragSession.startClientX);
      const dy = Math.abs(e.clientY - dragSession.startClientY);
      if (!dragSession.dragging && dx <= 5 && dy <= 5) return;

      if (!dragSession.dragging) {
        dragSession.dragging = true;
        setHoveredElement(null);
      }
      const pt = getNormPoint(e.clientX, e.clientY);
      if (!pt) return;

      const x = Math.min(dragSession.startX, pt.x);
      const y = Math.min(dragSession.startY, pt.y);
      const w = Math.max(0.015, Math.abs(pt.x - dragSession.startX));
      const h = Math.max(0.015, Math.abs(pt.y - dragSession.startY));

      el.commentComposer.hidden = true;
      el.draftBox.hidden = false;
      applyBoxStyles(el.draftBox, clampBox(x, y, w, h));
    });

    window.addEventListener('pointerup', (e) => {
      if (store.recording && store.recording.activeStroke) {
        store.recording.activeStroke.t = Date.now();
        store.recording.activeStroke = null;
        captureRecordingKeyframe(store.recording);
        return;
      }
      if (!dragSession) return;
      const session = dragSession;
      dragSession = null;

      const pt = getNormPoint(e.clientX, e.clientY);
      if (!pt) return;

      const isDrag = session.dragging &&
        (Math.abs(pt.x - session.startX) >= 0.015 || Math.abs(pt.y - session.startY) >= 0.015);

      if (isDrag) {
        const finalBox = clampBox(
          Math.min(session.startX, pt.x),
          Math.min(session.startY, pt.y),
          Math.abs(pt.x - session.startX),
          Math.abs(pt.y - session.startY)
        );
        openComposerForBox(finalBox);
        return;
      }

      if (session.hovered && session.hovered.box) {
        const [hx, hy, hw, hh] = session.hovered.box;
        openComposerForBox(clampBox(hx, hy, hw, hh), formatElementLabel(session.hovered));
        return;
      }

      openComposerForBox(clampBox(session.startX - 0.07, session.startY - 0.04, 0.14, 0.08));
    });
  }

  /* ---------------- Event Listeners ---------------- */

  function bindEvents() {
    el.brandHome.addEventListener('click', (e) => {
      e.preventDefault();
      if (store.scope) return;
      if (store.recording) stopRecording();
      setHashSilently('');
      loadReviewById('');
    });

    el.errorDismissBtn.addEventListener('click', clearError);

    el.reviewSelect.addEventListener('change', () => {
      const id = el.reviewSelect.value;
      if (id) window.location.hash = `#${encodeURIComponent(id)}`;
      else {
        setHashSilently('');
        loadReviewById('');
      }
    });

    window.addEventListener('hashchange', () => {
      if (store.suppressHashChange) return;
      if (location.hash.includes('pair=')) { location.reload(); return; }
      const id = getHashReviewId();
      if (store.scope && id !== store.scope) {
        history.replaceState(null, '', location.pathname + '#' + store.scope);
        return;
      }
      if (!id) loadReviewById('');
      else if (!store.state || store.state.id !== id) loadReviewById(id);
    });

    // Overflow menu
    function closeMoreMenu() {
      el.moreMenu.hidden = true;
      el.moreMenuBtn.setAttribute('aria-expanded', 'false');
    }

    el.moreMenuBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      const willOpen = el.moreMenu.hidden;
      el.moreMenu.hidden = !willOpen;
      el.moreMenuBtn.setAttribute('aria-expanded', String(willOpen));
    });

    document.addEventListener('click', (e) => {
      if (!el.moreMenu.hidden && !el.moreMenu.contains(e.target) && e.target !== el.moreMenuBtn) {
        closeMoreMenu();
      }
    });

    el.toggleCommentsMenuBtn.addEventListener('click', () => {
      closeMoreMenu();
      store.commentsHiddenByUser = !store.commentsHiddenByUser;
      render();
    });

    el.savePagePngBtn.addEventListener('click', () => {
      closeMoreMenu();
      saveCurrentPagePng();
    });

    // Recording controls
    el.recordBtn.addEventListener('click', () => {
      if (store.recording) stopRecording();
      else startRecording();
    });
    el.recordingVoiceBtn.addEventListener('click', toggleRecordingVoice);
    el.recordingStopBtn.addEventListener('click', stopRecording);

    // Submit batch
    el.submitBatchBtn.addEventListener('click', handleSubmitBatch);

    // Page navigation
    el.prevPageBtn.addEventListener('click', () => {
      if (store.currentPage > 1) {
        store.currentPage -= 1;
        closeComposer();
        render();
        if (store.recording) setTimeout(() => captureRecordingKeyframe(store.recording), 160);
      }
    });
    el.nextPageBtn.addEventListener('click', () => {
      if (!store.state) return;
      const total = Math.max(1, Number(getLatestVerObj(store.state).pages) || 1);
      if (store.currentPage < total) {
        store.currentPage += 1;
        closeComposer();
        render();
        if (store.recording) setTimeout(() => captureRecordingKeyframe(store.recording), 160);
      }
    });

    // Zoom
    function stepZoom(dir) {
      const curr = store.zoom === 'fit' ? 1 : store.zoom;
      if (dir > 0) store.zoom = ZOOM_STEPS.find((z) => z > curr + 0.001) || ZOOM_STEPS[ZOOM_STEPS.length - 1];
      else store.zoom = [...ZOOM_STEPS].reverse().find((z) => z < curr - 0.001) || ZOOM_STEPS[0];
      applyZoomToStage();
    }
    el.zoomInBtn.addEventListener('click', () => stepZoom(1));
    el.zoomOutBtn.addEventListener('click', () => stepZoom(-1));
    el.zoomResetBtn.addEventListener('click', () => {
      store.zoom = store.zoom === 'fit' ? 1 : 'fit';
      applyZoomToStage();
    });

    // Image load
    el.pageImage.addEventListener('load', () => {
      el.pageStage.classList.remove('is-loading');
      syncLongPageLayout();
    });
    el.pageImage.addEventListener('error', () => {
      el.pageStage.classList.remove('is-loading');
    });

    // Comment composer
    el.commentComposer.addEventListener('submit', (e) => {
      e.preventDefault();
      handleCreateComment(el.commentInput.value);
    });
    el.commentInput.addEventListener('keydown', (e) => {
      if (e.isComposing || e.keyCode === 229) return;
      if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
        e.preventDefault();
        handleCreateComment(el.commentInput.value);
      } else if (e.key === 'Escape') {
        e.preventDefault();
        closeComposer();
      }
    });
    el.commentInput.addEventListener('input', () => {
      if (el.commentInput.value.trim()) {
        el.commentInput.classList.remove('is-invalid');
        el.composerError.textContent = '';
        el.composerError.hidden = true;
      }
    });
    el.commentCancelBtn.addEventListener('click', closeComposer);

    // Recording modal
    el.recordingDiscardBtn.addEventListener('click', closeRecordingModal);
    el.recordingModal.addEventListener('click', (e) => {
      if (e.target === el.recordingModal) closeRecordingModal();
    });
    el.recordingDownloadBtn.addEventListener('click', () => {
      if (!store.pendingRecording || !store.state) return;
      const base = (store.state.name || 'recording').replace(/\.[^.]+$/, '');
      downloadBlob(store.pendingRecording.blob, `${base}-demo.webm`);
      showToast('已下载录制视频');
    });
    el.recordingSaveBtn.addEventListener('click', savePendingRecording);

    // Unified Hub & Agent settings modal
    el.agentPillBtn.addEventListener('click', openAgentModal);
    el.hubAgentConfigBtn.addEventListener('click', openAgentModal);
    el.hubNewSessionBtn.addEventListener('click', handleResetSession);
    el.agentModalCloseBtn.addEventListener('click', closeAgentModal);
    el.agentCancelBtn.addEventListener('click', closeAgentModal);
    el.agentModal.addEventListener('click', (e) => {
      if (e.target === el.agentModal) closeAgentModal();
    });
    el.agentPickFolderBtn.addEventListener('click', handlePickFolder);
    el.agentResetSessionBtn.addEventListener('click', handleResetSession);
    el.agentSettingsForm.addEventListener('submit', handleSaveAgentConfig);
    el.webLaunchForm.addEventListener('submit', handleWebLaunch);
    el.copyPresentCmdBtn.addEventListener('click', async () => {
      const cmd = 'agentreview present ';
      try {
        await navigator.clipboard.writeText(cmd);
        showToast('已复制命令前缀：agentreview present');
      } catch {
        showToast('请运行 agentreview present <文件路径>');
      }
    });

    // Keyboard shortcuts
    window.addEventListener('keydown', (e) => {
      if (e.isComposing) return;
      const tag = (e.target && e.target.tagName) || '';
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') {
        if (e.key === 'Escape' && !el.agentModal.hidden) closeAgentModal();
        return;
      }
      if (e.key === 'Escape') {
        if (!el.moreMenu.hidden) closeMoreMenu();
        else if (!el.agentModal.hidden) closeAgentModal();
        else if (!el.recordingModal.hidden) closeRecordingModal();
        else if (store.draftBox) closeComposer();
        return;
      }
      if (!store.state) return;
      if (e.key === 'ArrowLeft') el.prevPageBtn.click();
      else if (e.key === 'ArrowRight') el.nextPageBtn.click();
    });

    bindCanvasInteraction();
  }

  /* ---------------- Bootstrap ---------------- */

  function showConnectionNotice(reason = '') {
    if (disconnected) return;
    disconnected = true;
    clearInterval(sessionTimer);
    stopPolling();
    if (store.recording) stopRecording();
    if (store.pendingRecording?.url) URL.revokeObjectURL(store.pendingRecording.url);
    for (const video of document.querySelectorAll('video')) {
      video.pause();
      video.removeAttribute('src');
    }
    store.state = null;
    store.elementsCache.clear();
    store.reviews = store.allReviews = [];
    const notice = document.createElement('main');
    notice.className = 'connection-notice';
    notice.innerHTML = '<h1>连接本机 AgentReview</h1><p role="status"></p><p>在终端运行下面的命令打开已授权窗口。配对链接在 2 分钟内可用一次，窗口授权最长为 8 小时。</p><code>agentreview browser</code><div><button class="btn btn-primary">复制命令</button><button class="btn btn-subtle">检查连接</button></div>';
    notice.querySelector('[role=status]').textContent = reason;
    const code = notice.querySelector('code');
    if (/^#[0-9a-f]{32}$/.test(location.hash)) code.textContent += ' ' + location.hash.slice(1);
    const [copy, check] = notice.querySelectorAll('button');
    copy.onclick = async () => {
      try { await navigator.clipboard.writeText(code.textContent); copy.textContent = '已复制'; }
      catch { window.prompt('复制命令', code.textContent); }
    };
    check.onclick = () => location.reload();
    document.body.replaceChildren(notice);
  }

  function tryNativeResumeLink() {
    const match = location.hash.match(/^#([0-9a-f]{32})$/);
    const isMac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
    const explicitWeb = new URLSearchParams(location.search).get('viewer') === 'web';
    let hasPairedChannel = false;
    try { hasPairedChannel = Boolean(sessionStorage.getItem(viewKey)); } catch {}
    if (!match || !isMac || explicitWeb || hasPairedChannel) return false;
    const rid = match[1];
    const scheme = `agentreview://resume/${rid}`;
    const notice = document.createElement('main');
    notice.className = 'connection-notice';
    notice.innerHTML = '<h1>正在打开 AgentReview</h1><p role="status">正在恢复原来的交付物和审阅会话。</p><div><a class="btn btn-primary" rel="external" target="_blank">在 AgentReview 中继续</a><button class="btn btn-subtle">继续使用网页</button></div><p class="resume-hint">如果系统没有自动打开，请点击上面的按钮。网页模式仍可用。</p>';
    const open = notice.querySelector('a');
    open.href = scheme;
    notice.querySelector('button').onclick = () => {
      const next = new URL(location.href);
      next.searchParams.set('viewer', 'web');
      location.href = next.toString();
    };
    document.body.replaceChildren(notice);
    // Browsers permit this handoff from a user-opened local link. The visible
    // button remains available when the browser blocks automatic custom schemes.
    window.setTimeout(() => { try { location.href = scheme; } catch {} }, 80);
    return true;
  }

  async function checkSession() {
    if (checkingSession || !channel || disconnected || document.hidden) return;
    checkingSession = true;
    try {
      const response = await fetch(tabEndpoint('/api/session'), {cache:'no-store'});
      if (response.status === 403) {
        rememberChannel('');
        showConnectionNotice('当前窗口已断开或授权已过期。');
      }
    } catch { /* A temporary outage should not erase an unsent note. */ }
    finally { checkingSession = false; }
  }

  async function init() {
    if (tryNativeResumeLink()) return;
    const match = location.hash.match(/^#([0-9a-f]{32}&)?pair=([0-9a-f]{48})$/);
    try {
      if (match) {
        history.replaceState(null, '', location.pathname + (match[1] ? '#' + match[1].slice(0,-1) : ''));
        rememberChannel('');
        const paired = await fetch('/api/pair', {method:'POST', headers:{'X-Review':'1','Content-Type':'application/json'},
          body:JSON.stringify({code:match[2]})});
        const selector = paired.headers.get('X-AgentReview-Channel');
        if (!paired.ok || !selectorPattern.test(selector || '')) {
          showConnectionNotice('配对链接已失效或已经使用。');
          return;
        }
        rememberChannel(selector);
      } else {
        try { channel = sessionStorage.getItem(viewKey) || ''; } catch {}
      }
      if (!selectorPattern.test(channel)) { showConnectionNotice(); return; }
      const session = await fetch(tabEndpoint('/api/session'));
      if (!session.ok) {
        if (session.status === 403) rememberChannel('');
        showConnectionNotice('请重新连接这个窗口。');
        return;
      }
      store.scope = (await session.json()).review_id;
    } catch {
      showConnectionNotice('未能连接到本机服务，请检查连接。');
      return;
    }
    if (store.scope) history.replaceState(null, '', location.pathname + '#' + store.scope);
    sessionTimer = setInterval(checkSession, 15000);
    window.addEventListener('pageshow', checkSession);
    document.addEventListener('visibilitychange', checkSession);
    document.getElementById('logout-btn').addEventListener('click', async () => {
      if (store.recording || store.pendingRecording) {
        showError('请先完成或取消当前录制。');
        return;
      }
      try {
        const response = await fetch(tabEndpoint('/api/logout'), {method:'POST', headers:{'X-Review':'1'}});
        if (response.ok || response.status === 403) {
          rememberChannel('');
          showConnectionNotice('此窗口已断开。');
        }
        else showError('断开失败，请重试。');
      } catch { showError('本机服务暂不可用，请关闭当前页面。'); }
    });
    bindEvents();
    const initialId = store.scope || getHashReviewId();
    await Promise.all([loadReviewsList(), loadAgentConfig()]);
    if (initialId) await loadReviewById(initialId);
    else render();
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
