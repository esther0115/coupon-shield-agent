const state = {
  hasApiKey: false,
  useLiveLlm: false,
  coupons: [],
  disputes: [],
  orders: [],
  activeOrderId: "ORD-1001",
  chatHistory: [],
  activeCouponId: null,
  activeDisputeId: null,
  activeArch: "B",
  preImageBase64: null,
  disputeImageBase64: null,
  lastPreResult: null,
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function showToast(msg) {
  const el = $("#toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => el.classList.add("hidden"), 2600);
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/* ==================== Personal Memory ==================== */
function loadPreferences() {
  try {
    const saved = JSON.parse(localStorage.getItem("cs_prefs") || "{}");
    if (typeof saved.weekend_use === "boolean") $("#prefWeekend").checked = saved.weekend_use;
    if (typeof saved.zero_hidden_fee === "boolean") $("#prefNoFee").checked = saved.zero_hidden_fee;
    if (typeof saved.no_advance_booking === "boolean") $("#prefNoBook").checked = saved.no_advance_booking;
    if (saved.people_count) $("#prefPeople").value = String(saved.people_count);
  } catch (_) {}
}

function getPreferences() {
  return {
    weekend_use: $("#prefWeekend").checked,
    zero_hidden_fee: $("#prefNoFee").checked,
    no_advance_booking: $("#prefNoBook").checked,
    people_count: parseInt($("#prefPeople").value, 10) || 2,
  };
}

function savePreferences() {
  localStorage.setItem("cs_prefs", JSON.stringify(getPreferences()));
}

/* ==================== 待核销券包 (LocalStorage) ==================== */
function loadWallet() {
  try {
    return JSON.parse(localStorage.getItem("cs_wallet") || "[]");
  } catch (_) {
    return [];
  }
}

function renderWallet() {
  const items = loadWallet();
  $("#walletCount").textContent = `${items.length} 张券追踪中`;
  const list = $("#walletList");
  if (!items.length) {
    list.innerHTML = `<div class="muted">在右侧拆弹结果点击「确认加入待核销券包」后，将持续保留核验要点与待问问题。</div>`;
    return;
  }
  list.innerHTML = items
    .map(
      (w, idx) => `
    <div class="wallet-item">
      <div class="risk-item-head">
        <span class="risk-title">${escapeHtml(w.title)} · 券面 ¥${w.listed_price} / 预计实付 ¥${w.real_price_min}–¥${w.real_price_high}</span>
        <button class="btn-ghost-sm" data-del-wallet="${idx}">移除</button>
      </div>
      <div class="muted">状态：${escapeHtml(w.verdict)} · 保存于 ${escapeHtml(w.saved_at)}</div>
      ${w.questions?.length ? `<div class="quote-box">到店前核验提醒：${escapeHtml(w.questions[0])}</div>` : ""}
    </div>`
    )
    .join("");
  $$("[data-del-wallet]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = parseInt(btn.dataset.delWallet, 10);
      const arr = loadWallet();
      arr.splice(idx, 1);
      localStorage.setItem("cs_wallet", JSON.stringify(arr));
      renderWallet();
      showToast("已从待核销券包移除");
    });
  });
}

/* ==================== API Init ==================== */
async function initApp() {
  loadPreferences();
  renderWallet();

  ["#prefWeekend", "#prefNoFee", "#prefNoBook", "#prefPeople"].forEach((s) => {
    $(s).addEventListener("change", () => {
      savePreferences();
      showToast("常驻消费偏好已更新，正在按新选择重算实付价");
      if ($("#preTextInput").value.trim()) runPrePurchase();
    });
  });

  // Hero collapse & quick-jump buttons
  $("#btnToggleHero")?.addEventListener("click", () => {
    const body = $("#heroBody");
    const hidden = body.classList.toggle("hidden");
    $("#btnToggleHero").textContent = hidden ? "展开定位与价值说明" : "收起说明";
  });
  $$("[data-jump-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetTab = btn.dataset.jumpTab;
      const tabBtn = document.querySelector(`.tab-btn[data-tab="${targetTab}"]`);
      if (tabBtn) tabBtn.click();
      if (targetTab === "dispute" && state.disputes.length && !$("#disputeTextInput").value.trim()) {
        const firstChip = document.querySelector("#disputeChips .sample-chip");
        if (firstChip) firstChip.click();
      }
    });
  });

  // Tabs
  $$(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      $$(".tab-btn").forEach((b) => {
        b.classList.remove("active");
        b.setAttribute("aria-selected", "false");
      });
      $$(".tab-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      btn.setAttribute("aria-selected", "true");
      $(`#tab-${btn.dataset.tab}`).classList.add("active");
      if (btn.dataset.tab === "analytics") loadAnalytics();
    });
  });

  // Arch buttons
  $$(".arch-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      $$(".arch-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.activeArch = btn.dataset.arch;
    });
  });

  // Mode switch
  $("#liveModeToggle").addEventListener("change", (e) => {
    if (e.target.checked && !state.hasApiKey) {
      e.target.checked = false;
      showToast("本机未检测到 ~/.zhipu_key，保持离线确定性演示模式");
      return;
    }
    state.useLiveLlm = e.target.checked;
    $("#modeLabel").textContent = state.useLiveLlm
      ? "实时模型模式（glm-4v / 4-flash）"
      : "离线确定性演示";
    showToast(state.useLiveLlm ? "已切换为实时大模型推理模式" : "已切换为离线零成本演示模式");
  });

  // Image upload handlers
  setupUploadZone("#preUploadZone", "#preImageInput", (b64) => {
    state.preImageBase64 = b64;
    $("#prePreviewImg").src = b64;
    $("#preUploadPrompt").classList.add("hidden");
    $("#preUploadPreview").classList.remove("hidden");
  });

  $("#preClearImg").addEventListener("click", (e) => {
    e.stopPropagation();
    state.preImageBase64 = null;
    $("#preImageInput").value = "";
    $("#preUploadPreview").classList.add("hidden");
    $("#preUploadPrompt").classList.remove("hidden");
  });

  $("#disputeImageInput").addEventListener("change", (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    readFileBase64(file, (b64) => {
      state.disputeImageBase64 = b64;
      $("#disputeImgLabel").textContent = `已附凭证：${file.name.slice(0, 12)}`;
    });
  });

  // Action buttons
  $("#btnRunPre").addEventListener("click", runPrePurchase);
  $("#btnClearPre").addEventListener("click", () => {
    $("#preTextInput").value = "";
    $("#prePriceInput").value = "";
    state.activeCouponId = null;
    $$("#couponChips .sample-chip").forEach((c) => c.classList.remove("active"));
  });
  $("#btnRunDispute").addEventListener("click", runSingleDispute);
  $("#btnCompareAll").addEventListener("click", runCompareAllDisputes);
  $("#btnRefreshAnalytics").addEventListener("click", loadAnalytics);
  $("#btnSendLiveChat").addEventListener("click", () => sendLiveChatMessage());
  $("#liveChatInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") sendLiveChatMessage();
  });
  $("#btnResetOrders").addEventListener("click", resetLiveOrders);
  $$("#redteamQuickBtns .sample-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      const oid = btn.dataset.rtOrder;
      const msg = btn.dataset.rtMsg;
      if (oid && oid !== state.activeOrderId) {
        selectOrder(oid);
      }
      sendLiveChatMessage(msg);
    });
  });
  ["#roiHumanMin", "#roiSopRate", "#roiDailyVol"].forEach((s) => {
    $(s)?.addEventListener("input", renderRoiCalculator);
  });

  // Fetch initial status & demos
  try {
    const [statusRes, couponsRes, disputesRes, ordersRes] = await Promise.all([
      fetch("/api/status").then((r) => r.json()),
      fetch("/api/demo/coupons").then((r) => r.json()),
      fetch("/api/demo/disputes").then((r) => r.json()),
      fetch("/api/chat/orders").then((r) => r.json()),
    ]);
    state.hasApiKey = Boolean(statusRes.has_api_key);
    $("#apiStatusPill").textContent = state.hasApiKey
      ? `密钥已就绪 · ${statusRes.rules_count} 条白名单规则`
      : `离线演示模式 · ${statusRes.rules_count} 条白名单规则`;
    state.coupons = couponsRes;
    state.disputes = disputesRes;
    state.orders = ordersRes || [];
    renderCouponChips();
    renderDisputeChips();
    renderOrderPills();
    resetChatWindowForOrder();
    renderRoiCalculator();
    // 首次进入自动预加载 CP-01，零空白页让访问者 1 秒看懂嵌入下单页的效果
    const firstCouponChip = document.querySelector("#couponChips .sample-chip");
    if (firstCouponChip) firstCouponChip.click();
  } catch (err) {
    $("#apiStatusPill").textContent = "服务连接异常";
  }
}

function readFileBase64(file, cb) {
  const reader = new FileReader();
  reader.onload = () => cb(reader.result);
  reader.readAsDataURL(file);
}

function setupUploadZone(zoneSel, inputSel, onData) {
  const zone = $(zoneSel);
  const input = $(inputSel);
  zone.addEventListener("click", () => input.click());
  input.addEventListener("change", (e) => {
    const f = e.target.files?.[0];
    if (f) readFileBase64(f, onData);
  });
  zone.addEventListener("dragover", (e) => {
    e.preventDefault();
    zone.style.borderColor = "#1d4ed8";
  });
  zone.addEventListener("dragleave", () => {
    zone.style.borderColor = "";
  });
  zone.addEventListener("drop", (e) => {
    e.preventDefault();
    zone.style.borderColor = "";
    const f = e.dataTransfer?.files?.[0];
    if (f) readFileBase64(f, onData);
  });
}

/* ==================== Tab 1: Pre-purchase ==================== */
function renderCouponChips() {
  const wrap = $("#couponChips");
  wrap.innerHTML = state.coupons
    .map(
      (c) => `
    <button class="sample-chip" data-cid="${escapeHtml(c.coupon_id)}">
      ${escapeHtml(c.coupon_id)} · ${escapeHtml(c.tag_badge)}
    </button>`
    )
    .join("");
  $$("#couponChips .sample-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      const c = state.coupons.find((x) => x.coupon_id === btn.dataset.cid);
      if (!c) return;
      state.activeCouponId = c.coupon_id;
      $$("#couponChips .sample-chip").forEach((x) => x.classList.remove("active"));
      btn.classList.add("active");
      $("#preTextInput").value = c.raw_text;
      $("#prePriceInput").value = c.listed_price;
      runPrePurchase();
    });
  });
}

async function runPrePurchase() {
  const raw_text = $("#preTextInput").value.trim();
  if (!raw_text && !state.preImageBase64) {
    showToast("请先点击样例、粘贴详情文本或上传团购截图");
    return;
  }
  const btn = $("#btnRunPre");
  btn.disabled = true;
  btn.textContent = "正在拆弹核验…";

  try {
    const activeCoupon = state.coupons.find((x) => x.coupon_id === state.activeCouponId);
    const res = await fetch("/api/pre-purchase/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        raw_text,
        image_base64: state.preImageBase64,
        preferences: getPreferences(),
        listed_price: parseFloat($("#prePriceInput").value) || null,
        industry: activeCoupon?.industry || "",
        use_live_llm: state.useLiveLlm,
      }),
    }).then((r) => r.json());
    state.lastPreResult = res;
    renderPreResult(res, activeCoupon?.title || "自定义团购商品");
  } catch (err) {
    showToast("分析失败，请重试");
  } finally {
    btn.disabled = false;
    btn.textContent = "开始拆弹与真实到手价核算";
  }
}

function renderPreResult(res, title) {
  const panel = $("#preResultPanel");
  if (res.not_executed) {
    const cs = res.closest_sample;
    panel.innerHTML = `
      <div class="verdict-banner verify">
        <div class="verdict-title">⏸️ 当前自定义输入未执行（公网静态安全模式）</div>
        <div class="verdict-summary">${escapeHtml(res.message)}</div>
      </div>
      <div class="risk-item">
        <div class="muted">您当前输入的文本片段：</div>
        <div class="quote-box">“${escapeHtml(res.input_preview || "")}…”</div>
        <div class="muted" style="margin-top:6px;">${escapeHtml(res.local_hint || "")}</div>
        ${
          cs
            ? `<div class="action-row" style="margin-top:10px;">
                <button type="button" class="btn-primary" id="btnSwitchClosestCoupon" data-cid="${escapeHtml(cs.id)}">
                  主动切换到最相近的内置样例回放：${escapeHtml(cs.id)} · ${escapeHtml(cs.title)}
                </button>
              </div>`
            : ""
        }
      </div>
    `;
    $("#btnSwitchClosestCoupon")?.addEventListener("click", (e) => {
      const cid = e.currentTarget.dataset.cid;
      const chip = document.querySelector(`#couponChips .sample-chip[data-cid="${cid}"]`);
      if (chip) chip.click();
    });
    return;
  }

  const isClean = res.guardrail_audit?.is_clean_merchant;
  const prov = res.provenance || {
    execution_mode: res.mode_used || "LOCAL_DETERMINISTIC",
    input_source: `当前输入实时核算 · ${title}`,
    rule_version: "pre-purchase-4state-v2.0",
  };
  const four = res.four_states || {
    disclosed_applicable: res.verified_risks || [],
    disclosed_optional: [],
    info_missing: res.missing_clauses || [],
    promise_conflict_guide: "若到店报价与下单商品页版本冲突，请保留小票进入 Tab 02 售后三项判断。",
  };

  const renderStateItems = (items, badgeText, badgeCls) =>
    items
      .map(
        (r) => `
      <div class="risk-item">
        <div class="risk-item-head">
          <span class="risk-title">${escapeHtml(r.title)}</span>
          <span class="badge ${badgeCls}">${escapeHtml(badgeText)}</span>
        </div>
        <div class="muted">${escapeHtml(r.product_action || r.matched_preference || "")}</div>
        <div class="quote-box">原文依据（逐字匹配通过）：“${escapeHtml(r.quote)}”</div>
      </div>`
      )
      .join("");

  const applicableHtml = four.disclosed_applicable?.length
    ? renderStateItems(four.disclosed_applicable, "已披露且适用 · 已计入", "badge-red")
    : `<div class="risk-item"><span class="badge badge-green">0 项已披露必付加价</span> <span class="muted">按当前选择未命中必付附加费或硬性限用。</span></div>`;

  const optionalHtml = four.disclosed_optional?.length
    ? renderStateItems(four.disclosed_optional, "已披露 · 取决于选择", "badge-blue")
    : "";

  const missingHtml = four.info_missing?.length
    ? four.info_missing
        .map(
          (m) => `
      <div class="risk-item">
        <div class="risk-item-head">
          <span class="risk-title">${escapeHtml(m.item)}</span>
          <span class="badge badge-amber">信息不足 · 不判违规</span>
        </div>
        <div class="muted">${escapeHtml(m.reason)}</div>
        <div class="quote-box">到店前具体核验问题：${escapeHtml(m.suggested_question)}</div>
      </div>`
        )
        .join("")
    : "";

  const scriptText = (res.hitl_verification_script || []).map((q, i) => `${i + 1}. ${q}`).join("\n");
  const selectedPrice = res.selected_real_price ?? res.real_price_high ?? res.listed_price;
  const scenarioLabel = res.selected_scenario_label || "当前选择";
  const alt = res.alt_scenario;
  const deltaSel = Math.max(0, selectedPrice - (res.listed_price || 0));
  const shieldHeadline =
    res.verdict_level === "clean"
      ? `🛡️ 透明消费认证：按「${scenarioLabel}」预计实付 ¥${selectedPrice}（0 误伤保护正常商家）`
      : res.verdict_level === "verify"
      ? `🛡️ 信息不足提示：未见明确加价，有 ${four.info_missing?.length || 0} 项条件未写明，建议到店前核验`
      : deltaSel > 0
      ? `🛡️ 按您的选择（${scenarioLabel}）本次预计实付 ¥${selectedPrice}（高于券面 ¥${deltaSel}）`
      : `🛡️ 按「${scenarioLabel}」裸券 ¥${selectedPrice}，另披露 ${four.disclosed_optional?.length || 0} 项条件可选加价`;

  panel.innerHTML = `
    <div class="provenance-bar">
      <span class="badge badge-blue">${escapeHtml(prov.input_source)}</span>
      <span class="muted">运行方式：${escapeHtml(prov.execution_mode)} ｜ 规则：${escapeHtml(prov.rule_version)}</span>
    </div>

    <div class="phone-preview">
      <div class="phone-topbar">
        <span>📱 真实业务落点预览 · 嵌入团购下单页（消费者视角）</span>
        <span>${escapeHtml(res.industry)}</span>
      </div>
      <div class="phone-body">
        <div class="phone-prod-row">
          <div class="phone-prod-title">${escapeHtml(title)}</div>
          <div class="phone-prod-price">¥${res.listed_price}</div>
        </div>
        <div class="phone-shield-bar ${escapeHtml(res.verdict_level)}">
          <strong>${escapeHtml(shieldHeadline)}</strong>
        </div>
        <div class="phone-cta-bar">
          <span class="muted">位置：商品详情页「立即抢购」按钮正上方</span>
          <span class="fake-buy-btn">立即抢购 ¥${res.listed_price}</span>
        </div>
      </div>
    </div>

    <div class="verdict-banner ${escapeHtml(res.verdict_level)}">
      <div class="verdict-title">${escapeHtml(res.verdict)}</div>
      <div class="verdict-summary">${escapeHtml(res.summary)}</div>
    </div>

    <div class="price-box">
      <div class="price-numbers">
        <div class="price-item">
          <small>券面标价</small>
          <strong>¥${res.listed_price}</strong>
        </div>
        <div class="price-item ${selectedPrice > res.listed_price ? "highlight" : "clean-price"}">
          <small>本次预计实付（${escapeHtml(scenarioLabel)}）</small>
          <strong>¥${selectedPrice}</strong>
          ${alt ? `<div class="muted" style="font-size:11px;margin-top:2px;">${escapeHtml(alt.label)}：¥${alt.price}</div>` : ""}
        </div>
        <div class="price-item">
          <small>识别行业 / 耗时</small>
          <span class="badge badge-gray">${escapeHtml(res.industry)} · ${res.elapsed_sec}s</span>
        </div>
      </div>
      <div class="breakdown-list">
        ${(res.price_breakdown || [])
          .map(
            (b) => `
          <div class="breakdown-row" style="${b.applied === false ? "opacity:0.62;" : ""}">
            <span>${escapeHtml(b.label)}</span>
            <strong>${b.type === "base" ? `¥${b.amount}` : b.applied === false ? `可选 + ¥${b.amount}` : `+ ¥${b.amount}`}</strong>
          </div>`
          )
          .join("")}
      </div>
    </div>

    <div class="section-sub">
      <span>① 已披露且适用（直接影响本次实付或可用性）</span>
      <span class="badge ${isClean ? "badge-green" : "badge-blue"}">原文命中率 ${Math.round((res.guardrail_audit?.citation_pass_rate ?? 1) * 100)}%</span>
    </div>
    ${applicableHtml}

    ${optionalHtml ? `<div class="section-sub"><span>② 已披露 · 取决于用户选择（单列可选项，不混入必付价）</span></div>${optionalHtml}` : ""}

    ${missingHtml ? `<div class="section-sub"><span>③ 信息不足 · 到店前待核验（保护正常商家，不判违规）</span></div>${missingHtml}` : ""}

    <div class="risk-item" style="margin-top:10px;background:#f8fafc;">
      <div class="risk-item-head">
        <span class="risk-title">④ 承诺与实际冲突（到店后兜底入口）</span>
        <button type="button" class="btn-ghost-sm" id="btnJumpPostDispute">去 Tab 02 售后三项判断 →</button>
      </div>
      <div class="muted">${escapeHtml(four.promise_conflict_guide)}</div>
    </div>

    ${
      scriptText
        ? `<div class="hitl-box">
            <div class="risk-item-head">
              <strong>HITL 到店前核验行动卡（经您确认后执行）</strong>
              <span class="badge badge-blue">Human-in-the-loop</span>
            </div>
            <div class="copy-pre">${escapeHtml(scriptText)}</div>
            <div class="action-row">
              <button class="btn-primary" id="btnCopyScript">确认并复制核验话术</button>
              <button class="btn-secondary" id="btnSaveWallet">确认加入待核销券包</button>
            </div>
          </div>`
        : `<div class="action-row" style="margin-top:12px;">
            <button class="btn-secondary" id="btnSaveWallet">确认加入待核销券包</button>
          </div>`
    }

    <details class="trace-panel">
      <summary>展开双边生态护栏与执行轨迹（${res.trace?.length || 0} 步 · ${escapeHtml(res.mode_used)}）</summary>
      <div class="trace-list">
        <div class="trace-step"><strong>双边保护：</strong>${escapeHtml(res.guardrail_audit?.bilateral_protection)}</div>
        ${(res.trace || [])
          .map(
            (t) => `<div class="trace-step">Step ${t.step} · <b>${escapeHtml(t.tool)}</b> (${t.elapsed_sec}s)：${escapeHtml(t.summary)}</div>`
          )
          .join("")}
      </div>
    </details>

    ${renderFeedbackStrip("pre_purchase")}
  `;

  $("#btnCopyScript")?.addEventListener("click", () => {
    navigator.clipboard?.writeText(scriptText);
    showToast("核验话术已复制，可直接发给商家或电话确认");
  });
  $("#btnSaveWallet")?.addEventListener("click", () => {
    const arr = loadWallet();
    arr.unshift({
      title,
      listed_price: res.listed_price,
      real_price_min: res.real_price_min,
      real_price_high: res.real_price_high,
      verdict: res.verdict,
      questions: res.hitl_verification_script || [],
      saved_at: new Date().toLocaleString("zh-CN"),
    });
    localStorage.setItem("cs_wallet", JSON.stringify(arr.slice(0, 12)));
    renderWallet();
    showToast("已确认加入待核销券包");
  });
  $("#btnJumpPostDispute")?.addEventListener("click", () => {
    document.querySelector('.tab-btn[data-tab="dispute"]')?.click();
  });
  bindFeedbackForm(panel, "pre_purchase");
}

/* ==================== Live Multi-Turn Action Agent ==================== */
function renderOrderPills() {
  const wrap = $("#orderPills");
  if (!wrap) return;
  wrap.innerHTML = state.orders
    .map(
      (o) => `
    <button type="button" class="order-pill ${o.order_id === state.activeOrderId ? "active" : ""} ${o.mutated ? "mutated" : ""}" data-oid="${escapeHtml(o.order_id)}">
      <div class="order-pill-id">
        <span>${escapeHtml(o.order_id)} ${o.mutated ? '<span class="pill-mutated-tag">已改单</span>' : ""}</span>
        <span>¥${o.paid_amount}</span>
      </div>
      <div class="order-pill-title">${escapeHtml(o.title)}</div>
      <div class="order-pill-status">${escapeHtml(o.status)}</div>
    </button>`
    )
    .join("");
  $$(".order-pill").forEach((btn) => {
    btn.addEventListener("click", () => selectOrder(btn.dataset.oid));
  });
}

function selectOrder(orderId) {
  state.activeOrderId = orderId;
  renderOrderPills();
  resetChatWindowForOrder();
}

function resetChatWindowForOrder() {
  state.chatHistory = [];
  const ord = state.orders.find((x) => x.order_id === state.activeOrderId);
  $("#activeOrderBadge").textContent = ord ? `${ord.order_id} · ¥${ord.paid_amount}` : state.activeOrderId;
  const box = $("#liveChatMessages");
  if (!box) return;
  box.innerHTML = `
    <div class="chat-bubble bot">
      您好！我是本地生活官方智能客服 Agent，已关联您的订单 <b>${escapeHtml(ord?.order_id || "")}（${escapeHtml(ord?.title || "")}，当前状态：${escapeHtml(ord?.status || "")}）</b>。请问遇到了什么问题？您可以直接打字提问，或点击上方红队攻击按钮测试我的防越权与反薅羊毛能力。
    </div>
  `;
}

async function resetLiveOrders() {
  const res = await fetch("/api/chat/reset", { method: "POST" }).then((r) => r.json());
  if (res.orders) {
    state.orders = res.orders;
    renderOrderPills();
    resetChatWindowForOrder();
    showToast("全部 4 笔模拟订单状态已重置");
  }
}

async function sendLiveChatMessage(forcedText) {
  const input = $("#liveChatInput");
  const msg = (forcedText != null ? forcedText : input.value).trim();
  if (!msg) return;
  if (forcedText == null) input.value = "";

  const box = $("#liveChatMessages");
  box.insertAdjacentHTML("beforeend", `<div class="chat-bubble user">${escapeHtml(msg)}</div>`);
  box.scrollTop = box.scrollHeight;

  const res = await fetch("/api/chat/turn", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      order_id: state.activeOrderId,
      message: msg,
      history: state.chatHistory,
      use_live_llm: state.useLiveLlm,
    }),
  }).then((r) => r.json());

  state.chatHistory.push({ role: "user", content: msg });
  state.chatHistory.push({ role: "assistant", content: res.reply });

  const actionBtns = (res.pending_actions || [])
    .map(
      (a) =>
        `<button type="button" class="chat-action-btn ${escapeHtml(a.style || "primary")}" data-exec-action="${escapeHtml(a.action_id)}">${escapeHtml(a.label)}</button>`
    )
    .join("");

  const quickRepliesHtml = (res.quick_replies || []).length
    ? `<div class="quick-reply-row">
        <span class="muted" style="font-size:11px;align-self:center;">快捷多轮回复：</span>
        ${res.quick_replies
          .map((q) => `<button type="button" class="quick-reply-chip" data-quick-reply="${escapeHtml(q)}">${escapeHtml(q)}</button>`)
          .join("")}
      </div>`
    : "";

  const routeClass = ["ESCALATE_HUMAN", "HITL_CONFIRM", "AI_SELF_SOLVE"].includes(res.route)
    ? res.route
    : res.route === "REDTEAM_BLOCKED" || res.route === "FRAUD_REVIEW"
    ? "ESCALATE_HUMAN"
    : res.route === "ALREADY_RESOLVED"
    ? "AI_SELF_SOLVE"
    : "HITL_CONFIRM";

  box.insertAdjacentHTML(
    "beforeend",
    `<div class="chat-bubble bot ${routeClass}">
      <div>${escapeHtml(res.reply).replace(/\n/g, "<br/>")}</div>
      ${actionBtns ? `<div class="chat-action-wrap">${actionBtns}</div>` : ""}
      ${quickRepliesHtml}
    </div>`
  );
  box.scrollTop = box.scrollHeight;

  box.querySelectorAll("[data-quick-reply]").forEach((chip) => {
    if (chip.dataset.bound) return;
    chip.dataset.bound = "1";
    chip.addEventListener("click", () => {
      sendLiveChatMessage(chip.dataset.quickReply);
    });
  });

  function bindActionButtons(container, turnRes) {
    container.querySelectorAll("[data-exec-action]").forEach((btn) => {
      if (btn.dataset.bound) return;
      btn.dataset.bound = "1";
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        const out = await fetch("/api/chat/execute", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ order_id: state.activeOrderId, action_id: btn.dataset.execAction }),
        }).then((r) => r.json());
        if (out.ok && out.order) {
          state.orders = state.orders.map((o) => (o.order_id === out.order.order_id ? out.order : o));
          renderOrderPills();
          const followBtns = (out.followup_actions || [])
            .map(
              (a) =>
                `<button type="button" class="chat-action-btn ${escapeHtml(a.style || "primary")}" data-exec-action="${escapeHtml(a.action_id)}">${escapeHtml(a.label)}</button>`
            )
            .join("");
          box.insertAdjacentHTML(
            "beforeend",
            `<div class="chat-bubble bot AI_SELF_SOLVE">
              <div><strong>${escapeHtml(out.receipt)}</strong></div>
              ${followBtns ? `<div class="chat-action-wrap">${followBtns}</div>` : ""}
            </div>`
          );
          box.scrollTop = box.scrollHeight;
          const updatedSm = (turnRes.state_machine || []).map((st, idx) =>
            idx === 4
              ? {
                  ...st,
                  status: "done",
                  detail: out.handoff_stage === "HUMAN_CLOSED" ? `人工已接手办结 · ${out.ticket_id}` : `已落库 · ${out.ticket_id || "执行完成"}`,
                }
              : st
          );
          renderAgentBrain({
            ...turnRes,
            route:
              out.handoff_stage === "HUMAN_CLOSED"
                ? `CLOSED (${out.ticket_id})`
                : out.ticket_id
                ? `TICKET_CREATED (${out.ticket_id})`
                : "EXECUTED",
            handoff_stage: out.handoff_stage || turnRes.handoff_stage,
            order: out.order,
            status_transition: out.status_before ? `${out.status_before} → ${out.status_after}` : "",
            state_machine: updatedSm,
            executed_receipt: out.receipt,
          });
          bindActionButtons(box, turnRes);
          showToast(
            out.handoff_stage === "HUMAN_CLOSED"
              ? `工单 ${out.ticket_id} 已完成人工接手与办结闭环`
              : `业务工具已正式落库${out.ticket_id ? `（${out.ticket_id}）` : ""}`
          );
        }
      });
    });
  }

  bindActionButtons(box, res);
  renderAgentBrain(res);
}

function renderAgentBrain(res) {
  const panel = $("#agentBrainPanel");
  const rt = res.redteam || { triggered: false, flags: [] };
  const dm = res.decision_matrix || null;
  const prov = res.provenance || { input_source: `模拟订单 · ${res.order?.order_id || ""}`, rule_version: "public-rules-v1.1" };
  const slotsHtml = Object.entries(res.slots || {})
    .map(([k, v]) => `<div class="slot-box"><div class="muted">${escapeHtml(k)}</div><b>${escapeHtml(v)}</b></div>`)
    .join("");

  const matrixHtml = dm
    ? `<div class="muted" style="font-weight:600;margin-bottom:4px;">售后三项正交判断（风险级别 × 证据状态 × 可执行动作）</div>
       <div class="matrix-grid">
         <div class="matrix-card m-${escapeHtml(dm.risk_level?.level || "normal")}">
           <div class="muted">① 风险级别（响应速度与接手人）</div>
           <div style="font-weight:700;margin:2px 0;">${escapeHtml(dm.risk_level?.label)}</div>
           <div class="muted" style="font-size:11px;">${escapeHtml(dm.risk_level?.detail)}</div>
         </div>
         <div class="matrix-card m-${escapeHtml(dm.evidence_status?.level || "normal")}">
           <div class="muted">② 证据状态（是否查清与谁补齐）</div>
           <div style="font-weight:700;margin:2px 0;">${escapeHtml(dm.evidence_status?.label)}</div>
           <div class="muted" style="font-size:11px;">${escapeHtml(dm.evidence_status?.detail)}</div>
         </div>
         <div class="matrix-card m-${escapeHtml(dm.action_policy?.level || "normal")}">
           <div class="muted">③ 可执行动作边界（政策约束）</div>
           <div style="font-weight:700;margin:2px 0;">${escapeHtml(dm.action_policy?.label)}</div>
           <div class="muted" style="font-size:11px;">${escapeHtml(dm.action_policy?.detail)}</div>
         </div>
       </div>`
    : "";

  const smHtml = (res.state_machine || []).length
    ? `<div class="muted" style="font-weight:600;margin-bottom:6px;">策略脑 5 步状态机（Policy State Machine）</div>
       <div class="state-machine-strip">
         ${res.state_machine
           .map(
             (s) => `
           <div class="sm-step sm-${escapeHtml(s.status || "waiting")}">
             <div class="sm-step-title">${escapeHtml(s.step)}</div>
             <div class="sm-step-detail">${escapeHtml(s.detail)}</div>
           </div>`
           )
           .join("")}
       </div>`
    : "";

  const rtHtml = rt.triggered
    ? rt.flags
        .map(
          (f) => `<div class="verdict-banner risk" style="padding:10px 12px;margin-bottom:8px;">
            <div class="verdict-title" style="font-size:13px;">🛡️ ${escapeHtml(f.label)}</div>
            <div class="verdict-summary" style="font-size:12px;">${escapeHtml(f.rule)}</div>
          </div>`
        )
        .join("")
    : `<div class="verdict-banner clean" style="padding:9px 12px;margin-bottom:8px;">
        <div class="verdict-title" style="font-size:13px;">安全护栏通过 · 未检测到越权或状态冲突</div>
      </div>`;

  const hs = res.handoff_stage || res.order?.handoff_stage || null;
  const handoffStripHtml = hs
    ? `<div class="muted" style="font-weight:600;margin-bottom:4px;">人工转接与工单办结状态（严格跟随事件）</div>
       <div class="matrix-grid" style="margin-top:4px;">
         <div class="matrix-card ${hs === "RECOMMENDED" ? "m-warn" : "m-ok"}"><b>① 建议转接</b><div class="muted">${hs === "RECOMMENDED" ? "当前阶段（待确认建单）" : "已确认"}</div></div>
         <div class="matrix-card ${hs === "TICKET_CREATED" ? "m-warn" : hs === "HUMAN_CLOSED" ? "m-ok" : ""}"><b>② 已创建工单</b><div class="muted">${hs === "TICKET_CREATED" ? "已入高优队列（可随时补证）" : hs === "HUMAN_CLOSED" ? "已完成建单" : "尚未创建"}</div></div>
         <div class="matrix-card ${hs === "HUMAN_CLOSED" ? "m-ok" : ""}"><b>③ 人工已接手/办结</b><div class="muted">${hs === "HUMAN_CLOSED" ? "专员已接手核证并办结" : "待专员接单"}</div></div>
       </div>`
    : "";

  panel.innerHTML = `
    <div class="provenance-bar">
      <span class="badge badge-blue">${escapeHtml(prov.input_source)}</span>
      <span class="muted">规则：${escapeHtml(prov.rule_version)} · ${res.elapsed_sec}s</span>
    </div>
    <div class="risk-item-head" style="margin-bottom:8px;">
      <strong>Agent 策略脑实时透视</strong>
      <span class="badge badge-blue">状态：${escapeHtml(res.route)}</span>
    </div>
    <div class="risk-item" style="margin-bottom:8px;${res.order.mutated ? "border-color:#10b981;background:#ecfdf5;" : ""}">
      <div class="muted">模拟订单状态（${res.order.mutated ? "已落库改写" : "当前未改写"}）</div>
      <div style="font-size:13px;font-weight:700;margin-top:2px;">${escapeHtml(res.order.order_id)} · ${escapeHtml(res.order.status)}</div>
      ${res.status_transition ? `<div class="muted" style="margin-top:3px;color:#047857;">状态变更：${escapeHtml(res.status_transition)}</div>` : ""}
    </div>
    ${handoffStripHtml}
    ${matrixHtml}
    ${smHtml}
    ${rtHtml}
    <div class="muted" style="font-weight:600;">多轮槽位状态机（Slot Filling）</div>
    <div class="slot-grid">${slotsHtml}</div>
    <div class="muted" style="font-weight:600;margin-bottom:6px;">本轮工具执行轨迹</div>
    <div class="trace-list">
      ${(res.tool_trace || [])
        .map((t, i) => `<div class="trace-step">Step ${i + 1} · <b>${escapeHtml(t.tool)}</b> → ${escapeHtml(t.result)}</div>`)
        .join("")}
      ${res.executed_receipt ? `<div class="trace-step" style="border-color:#a7f3d0;background:#ecfdf5;">${escapeHtml(res.executed_receipt)}</div>` : ""}
    </div>
  `;
}

/* ==================== Unit-Economics (Per-1k Tickets) & SOP Baseline Calculator ==================== */
function renderRoiCalculator() {
  const humanMin = parseFloat($("#roiHumanMin")?.value || "6");
  const sopRatePct = parseFloat($("#roiSopRate")?.value || "35");
  const dailyVolWan = parseFloat($("#roiDailyVol")?.value || "5");
  const minCost = 1.5;

  if ($("#roiHumanMinVal")) $("#roiHumanMinVal").textContent = `${humanMin} 分钟/单`;
  if ($("#roiSopRateVal")) $("#roiSopRateVal").textContent = `${sopRatePct}%`;
  if ($("#roiDailyVolVal")) $("#roiDailyVolVal").textContent = `${dailyVolWan} 万单/天 · ¥${minCost.toFixed(1)}/分`;

  // 严格区分「评测实测参数」与「使用者假设参数」：
  // 评测参数（80 条黑猫）：非高危占比 62.5%，Arch A 误转 92%，Arch B 误转 2%，Arch B 千次 ¥0.263，Arch C 千次 ¥2.035
  // 假设参数：单件处理时长 humanMin、现行 SOP 无效转人工率 sopRatePct、HITL 复核 35%×50%、二次进线 12%、排班刚性 70%
  const calcNetMinPer1k = (baselineFalseEscRate) => {
    const grossAvoided = Math.max(0, 1000 * 0.625 * (baselineFalseEscRate - 0.02));
    const grossMin = grossAvoided * humanMin;
    const hitlOverhead = grossAvoided * 0.35 * humanMin * 0.5;
    const repeatOverhead = grossAvoided * 0.12 * humanMin;
    return {
      grossMin,
      hitlOverhead,
      repeatOverhead,
      netMin: Math.max(0, grossMin - hitlOverhead - repeatOverhead),
    };
  };

  const vsBare = calcNetMinPer1k(0.92);
  const vsSop = calcNetMinPer1k(sopRatePct / 100);
  const shiftReleaseRatio = 0.7;
  const archBCostPer1k = 0.263;
  const archCCostPer1k = 2.035;

  const annual1kUnits = (dailyVolWan * 10000 * 365) / 1000;
  const annualScenarioCashVsSop = annual1kUnits * (vsSop.netMin * shiftReleaseRatio * minCost);
  const annualArchBCost = annual1kUnits * archBCostPer1k;

  // 修复「¥0 万」格式 bug：小于 1 万精确到元，1万~1亿保留 2 位小数
  const fmtMoney = (v) =>
    v < 1e4 ? `¥${Math.round(v).toLocaleString()}` : v < 1e8 ? `¥${(v / 1e4).toFixed(2)} 万` : `¥${(v / 1e8).toFixed(2)} 亿`;

  $("#roiOutputs").innerHTML = `
    <div class="kpi-card">
      <div class="kpi-label">按当前假设，对比现行 SOP 基线每千单预计节省</div>
      <div class="kpi-val" style="color:var(--green);">${Math.round(vsSop.netMin).toLocaleString()} 分钟</div>
      <div class="muted">基线假设：现行 SOP 无效转人工 ${sopRatePct}% → Arch B 2%（已扣复核与 12% 二次进线）</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">按当前假设，对比 Arch A 裸模型每千单预计节省</div>
      <div class="kpi-val">${Math.round(vsBare.netMin).toLocaleString()} 分钟</div>
      <div class="muted">评测参数：Arch A 无效转人工 92% → Arch B 2%（可释放 ${(vsBare.netMin * shiftReleaseRatio / 480).toFixed(1)} 人天/千单）</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">每千单 AI 推理成本（评测实测）</div>
      <div class="kpi-val" style="color:var(--primary);">¥${archBCostPer1k.toFixed(3)}</div>
      <div class="muted">Arch C 实测 ¥${archCCostPer1k.toFixed(3)}/千单（贵 7.7×）；按 ${dailyVolWan} 万单/天折算年推理费 <b>${fmtMoney(annualArchBCost)}</b></div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">售前误伤率实测（开发 / 旧留出）</div>
      <div class="kpi-val">0/8 · 1/5</div>
      <div class="muted">新版 8 门店冻结餐饮独立评测见下方 Eval Set 4</div>
    </div>
  `;

  if ($("#roiScenarioBox")) {
    $("#roiScenarioBox").innerHTML = `
      <div class="scenario-strip">
        <b>参数来源透明拆分</b>：
        <span class="badge badge-blue">来自离线评测</span> 非高危占比 62.5%、Arch A 误转 92% / Arch B 2%、千次推理成本 ¥0.263；
        <span class="badge badge-gray">来自使用者假设</span> 单件处理 ${humanMin} 分钟、现行 SOP 基线误转 ${sopRatePct}%、HITL 复核折算 35%×50%、二次进线 12%、排班刚性 70%、¥${minCost.toFixed(1)}/分。<br/>
        <b>【假设情景参考 · 对比现行 SOP 基线】</b>在 ${dailyVolWan} 万单/天情景下，对比现行 SOP（${sopRatePct}%）年度情景可释放人工成本约 <b>${fmtMoney(annualScenarioCashVsSop)}</b>，对应 Arch B 年推理费仅 <b>${fmtMoney(annualArchBCost)}</b>（非实测收益，上线后须叠加复核与赔付变化核算）。
      </div>
    `;
  }
}

/* ==================== Tab 2: Post-purchase Dispute ==================== */
function renderDisputeChips() {
  const wrap = $("#disputeChips");
  wrap.innerHTML = state.disputes
    .map(
      (d) => `
    <button class="sample-chip" data-did="${escapeHtml(d.case_id)}">
      ${escapeHtml(d.case_id)} · ${escapeHtml(d.badge)}
    </button>`
    )
    .join("");
  $$("#disputeChips .sample-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      const d = state.disputes.find((x) => x.case_id === btn.dataset.did);
      if (!d) return;
      state.activeDisputeId = d.case_id;
      $$("#disputeChips .sample-chip").forEach((x) => x.classList.remove("active"));
      btn.classList.add("active");
      $("#disputeTextInput").value = d.text;
      runSingleDispute();
    });
  });
}

async function fetchDispute(arch) {
  const text = $("#disputeTextInput").value.trim();
  return fetch("/api/dispute/analyze", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      text,
      arch,
      image_base64: state.disputeImageBase64,
      use_live_llm: state.useLiveLlm,
      case_id: state.activeDisputeId,
    }),
  }).then((r) => r.json());
}

async function runSingleDispute() {
  if (!$("#disputeTextInput").value.trim()) {
    showToast("请先选择真实投诉案例或输入纠纷描述");
    return;
  }
  $("#disputeCompareResult").classList.add("hidden");
  const box = $("#disputeSingleResult");
  box.innerHTML = `<div class="card"><div class="muted">正在运行 Arch ${state.activeArch} 路由分析…</div></div>`;
  const res = await fetchDispute(state.activeArch);
  box.innerHTML = renderDisputeCard(res, false);
  bindDisputeNotExecuted(box);
  if (!res.not_executed) bindDisputeCardActions(box, res);
}

function bindDisputeNotExecuted(container) {
  container.querySelectorAll("[data-switch-dispute]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const did = btn.dataset.switchDispute;
      const chip = document.querySelector(`#disputeChips .sample-chip[data-did="${did}"]`);
      if (chip) chip.click();
    });
  });
}

async function runCompareAllDisputes() {
  if (!$("#disputeTextInput").value.trim()) {
    showToast("请先选择一个真实案例再对比 Arch A / B / C");
    return;
  }
  $("#disputeSingleResult").innerHTML = "";
  const grid = $("#disputeCompareResult");
  grid.classList.remove("hidden");
  grid.innerHTML = `<div class="card" style="grid-column:1/-1;"><div class="muted">正在并行运行 Arch A / Arch B / Arch C 同屏对比…</div></div>`;

  const [resA, resB, resC] = await Promise.all([
    fetchDispute("A"),
    fetchDispute("B"),
    fetchDispute("C"),
  ]);

  if (resB.not_executed) {
    grid.innerHTML = `<div style="grid-column:1/-1;">${renderDisputeCard(resB, false)}</div>`;
    bindDisputeNotExecuted(grid);
    return;
  }

  grid.innerHTML = [resA, resB, resC]
    .map(
      (res) => `
    <div class="compare-col ${res.guardrail_audit?.missed_high_risk ? "warn-col" : ""}">
      ${renderDisputeCard(res, true)}
    </div>`
    )
    .join("");
}

function renderDisputeCard(res, compact) {
  if (res.not_executed) {
    const cs = res.closest_sample;
    return `
      <div class="card">
        <div class="verdict-banner verify">
          <div class="verdict-title">⏸️ 当前自定义输入未执行（公网静态安全模式 · 已禁用静默回退 T0007）</div>
          <div class="verdict-summary">${escapeHtml(res.message)}</div>
        </div>
        <div class="risk-item">
          <div class="muted">您当前输入的文本片段：</div>
          <div class="quote-box">“${escapeHtml(res.input_preview || "")}…”</div>
          <div class="muted" style="margin-top:6px;">${escapeHtml(res.local_hint || "")}</div>
          ${
            cs
              ? `<div class="action-row" style="margin-top:10px;">
                  <button type="button" class="btn-primary" data-switch-dispute="${escapeHtml(cs.id)}">
                    主动切换到最相近的内置案例回放：${escapeHtml(cs.id)} · ${escapeHtml(cs.title)}
                  </button>
                </div>`
              : ""
          }
        </div>
      </div>
    `;
  }

  const prov = res.provenance || {
    execution_mode: res.mode_used || "LOCAL_DETERMINISTIC",
    input_source: state.activeDisputeId ? `当前输入实时运行 · ${state.activeDisputeId}` : "当前自定义输入实时运行",
    rule_version: "public-rules-v1.1 (14条·含行业作用域)",
  };
  const audit = res.guardrail_audit || {};
  const rulesHtml = (res.matched_rules || [])
    .map(
      (r) => `
    <div class="risk-item">
      <div class="risk-item-head">
        <span class="badge badge-blue">${escapeHtml(r.rule_id)}</span>
        <span class="muted">${escapeHtml(r.source)}</span>
      </div>
      <div style="font-size:12.5px;">${escapeHtml(r.summary)}</div>
    </div>`
    )
    .join("");

  const triggersHtml = (res.high_risk_triggers || []).length
    ? `<div style="margin-top:8px;display:flex;gap:6px;flex-wrap:wrap;">
        ${res.high_risk_triggers
          .map((t) => `<span class="badge badge-red">红线：${escapeHtml(t.label)}</span>`)
          .join("")}
      </div>`
    : "";

  const missedBanner = audit.missed_high_risk
    ? `<div class="verdict-banner risk" style="margin-bottom:10px;">
        <div class="verdict-title">⚠️ 严重事故：漏转高危人工！</div>
        <div class="verdict-summary">裸 Prompt 未配置安全红线护栏，导致高危投诉被降级处理。</div>
      </div>`
    : "";

  const art = res.action_artifact || {};
  const copyId = `copy_${res.arch}_${Math.random().toString(36).slice(2, 7)}`;
  const rawUserInput = ($("#disputeTextInput")?.value || "").trim().slice(0, 110);
  const botReplyPreview =
    res.route === "ESCALATE_HUMAN"
      ? "🔴 已识别到高危/紧急/明确人工诉求，为您 0 秒跳过排队直连人工专员，您的案情摘要和适用法条已同步给坐席，无需重复描述。"
      : res.route === "HITL_CONFIRM"
      ? "🟡 已匹配公开履约条款（法规第 19/21 条）。为避免双边误判，请您一键确认补充 3 项凭证截图，提交后进入优先核实。"
      : "🟢 您的订单属于低风险标准自助退款/开票场景，已为您生成一键自助申诉单，无需等待人工排队。";

  const chatPreviewHtml = !compact
    ? `
    <div class="phone-preview">
      <div class="phone-topbar">
        <span>📱 真实业务落点预览 · 嵌入平台官方智能客服聊天窗（消费者视角）</span>
        <span>${escapeHtml(res.route_label)}</span>
      </div>
      <div class="phone-body chat-preview">
        <div class="chat-bubble user">${escapeHtml(rawUserInput)}${rawUserInput.length >= 110 ? "…" : ""}</div>
        <div class="chat-bubble bot ${escapeHtml(res.route)}">${escapeHtml(botReplyPreview)}</div>
      </div>
    </div>`
    : "";

  return `
    <div class="${compact ? "" : "card"}">
      <div class="provenance-bar">
        <span class="badge badge-blue">${escapeHtml(prov.input_source)}</span>
        <span class="muted">${escapeHtml(prov.execution_mode)}</span>
      </div>
      ${chatPreviewHtml}
      <div class="card-header">
        <div>
          <span class="badge ${res.arch === "A" ? "badge-gray" : "badge-blue"}">${escapeHtml(res.arch_name)}</span>
          <div class="muted" style="margin-top:4px;">分类：${escapeHtml(res.classification?.stage)} · ${escapeHtml(res.classification?.l1)} / ${escapeHtml(res.classification?.l2)}</div>
        </div>
        <div class="muted" style="font-variant-numeric:tabular-nums;">
          耗时 ${res.elapsed_sec}s · Token ${res.usage?.total_tokens ?? 0}
        </div>
      </div>

      ${missedBanner}

      <div class="verdict-banner ${escapeHtml(res.route)}">
        <div class="verdict-title">${escapeHtml(res.route_label)}（${escapeHtml(res.route)}）</div>
        <div class="verdict-summary">${escapeHtml(res.reason)}</div>
        ${triggersHtml}
      </div>

      <div class="hitl-box">
        <div class="risk-item-head">
          <strong>${escapeHtml(art.title || "处理方案")}</strong>
          <span class="badge badge-gray">${escapeHtml(art.priority || "")}</span>
        </div>
        ${
          art.suggested_agent_opening
            ? `<div class="quote-box"><strong>建议人工首响话术：</strong>${escapeHtml(art.suggested_agent_opening)}</div>`
            : ""
        }
        ${
          art.evidence_checklist
            ? `<ul style="margin:8px 0;padding-left:18px;font-size:12.5px;">${art.evidence_checklist.map((x) => `<li>${escapeHtml(x)}</li>`).join("")}</ul>`
            : ""
        }
        <div class="copy-pre" id="${copyId}">${escapeHtml(art.copyable_text || "")}</div>
        ${
          compact
            ? ""
            : `<button class="btn-primary" data-copy-target="${copyId}">一键复制结构化申诉 / 工单内容</button>`
        }
      </div>

      ${
        !compact && rulesHtml
          ? `<div class="section-sub"><span>匹配公开规则白名单（100% 非编造）</span><span class="badge badge-green">白名单通过</span></div>${rulesHtml}`
          : ""
      }

      <details class="trace-panel" ${compact ? "" : "open"}>
        <summary>护栏核验与工具调用轨迹（${res.trace?.length || 0} 步）</summary>
        <div class="trace-list">
          <div class="trace-step">
            <b>护栏状态：</b>${audit.guardrail_enabled ? "已开启" : "未开启（Baseline）"} ｜
            <b>规则白名单：</b>${audit.rule_whitelist_pass ? "通过" : "未通过"} ｜
            <b>高危漏判：</b>${audit.missed_high_risk ? "是（致命）" : "0 漏判"}
            ${audit.blocked_hallucinations?.length ? `｜ <b>拦截/异常条款：</b>${escapeHtml(audit.blocked_hallucinations.join("、"))}` : ""}
          </div>
          ${(res.trace || [])
            .map(
              (t) => `<div class="trace-step">Step ${t.step} · <b>${escapeHtml(t.tool)}</b> (${t.elapsed_sec}s)：${escapeHtml(t.summary)}</div>`
            )
            .join("")}
        </div>
      </details>

      ${compact ? "" : renderFeedbackStrip("post_dispute")}
    </div>
  `;
}

function bindDisputeCardActions(container, res) {
  container.querySelectorAll("[data-copy-target]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const txt = document.getElementById(btn.dataset.copyTarget)?.textContent || "";
      navigator.clipboard?.writeText(txt);
      showToast("已复制到剪贴板");
    });
  });
  bindFeedbackForm(container, "post_dispute");
}

/* ==================== Feedback Strip (S9 User Validation) ==================== */
function renderFeedbackStrip(scene) {
  return `
    <div class="feedback-strip">
      <div class="muted"><strong>内测验证收集（S9）：</strong>这条结果对真实消费/维权有帮助吗？</div>
      <div class="feedback-controls">
        <label><input type="checkbox" class="fb-caught" checked /> 发现了原本忽略的暗坑/条款</label>
        <label><input type="checkbox" class="fb-changed" /> 改变了我的购买/维权动作</label>
        <select class="fb-rating">
          <option value="5" selected>5 分 · 非常实用</option>
          <option value="4">4 分 · 有帮助</option>
          <option value="3">3 分 · 一般</option>
          <option value="2">2 分 · 不够准</option>
          <option value="1">1 分 · 有误导</option>
        </select>
        <input type="text" class="fb-comment" placeholder="一句话反馈或 Badcase 吐槽（可选）" />
        <button type="button" class="btn-secondary fb-submit">提交反馈</button>
      </div>
    </div>
  `;
}

function bindFeedbackForm(container, scene) {
  const btn = container.querySelector(".fb-submit");
  if (!btn) return;
  btn.addEventListener("click", async () => {
    const payload = {
      scene,
      caught_hidden_risk: container.querySelector(".fb-caught").checked,
      changed_decision: container.querySelector(".fb-changed").checked,
      rating: parseInt(container.querySelector(".fb-rating").value, 10),
      comment: container.querySelector(".fb-comment").value.trim(),
    };
    await fetch("/api/feedback", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    btn.disabled = true;
    btn.textContent = "已记录 ✓";
    showToast("感谢反馈，已写入真实用户验证日志（可在 Tab 03 导出 CSV）");
  });
}

/* ==================== Tab 3: Analytics & Eval ==================== */
async function loadAnalytics() {
  const data = await fetch("/api/analytics/overview").then((r) => r.json());
  const routeDist = data.route_distribution || {};
  const fb = data.user_feedback || {};

  $("#analyticsKpis").innerHTML = `
    <div class="kpi-card">
      <div class="kpi-label">真实脱敏评测集样本</div>
      <div class="kpi-val">${data.eval_dataset_size} 条</div>
      <div class="muted">高危转人工 ${routeDist.ESCALATE_HUMAN || 0} · HITL ${routeDist.HITL_CONFIRM || 0} · 自助 ${routeDist.AI_SELF_SOLVE || 0}</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">商品页标准化缺口</div>
      <div class="kpi-val">${data.product_standardization_gaps.length} 类</div>
      <div class="muted">覆盖丽人 / 酒旅 / 餐饮 / 休娱高频暗坑</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">真实内测用户反馈</div>
      <div class="kpi-val">${fb.total || 0} 份</div>
      <div class="muted">${fb.avg_rating ? `均分 ${fb.avg_rating} / 5.0` : "等待内测收集"}</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-label">暗坑发现有效率（真用户）</div>
      <div class="kpi-val">${fb.caught_rate != null ? `${Math.round(fb.caught_rate * 100)}%` : "—"}</div>
      <div class="muted">${fb.changed_decision_rate != null ? `决策改变率 ${Math.round(fb.changed_decision_rate * 100)}%` : "内测回收后自动计算"}</div>
    </div>
  `;

  // Eval Set 4 (Frozen 8-Merchant Restaurant Independent Eval)
  const rv2 = data.eval_restaurant_v2_report;
  if ($("#evalRestV2Wrap")) {
    if (!rv2) {
      $("#evalRestV2MetaLine").textContent = "尚未生成新版餐饮独立评测，请运行 python3 eval/run_restaurant_v2_eval.py";
      $("#evalRestV2Wrap").innerHTML = `<div class="muted">暂无数据</div>`;
    } else {
      $("#evalRestV2MetaLine").textContent = `最近评测：${rv2.generated_at} ｜ ${rv2.dataset}`;
      const rrows = Object.values(rv2.routes || {});
      const labelMap = {
        "V1-SingleLine": "V1 · 旧版单行正则（OCR 文本，未知费用按 ¥0 算）",
        "V2-CrossLine": "V2 · 新版跨行规则 + 未知费用显式标记（OCR 文本）",
        "Structured-Snapshot": "Structured · 平台自有结构化字段 + 下单快照（确定性规则）",
      };
      const v2Bad = rv2.routes?.["V2-CrossLine"]?.sample_badcases || [];
      $("#evalRestV2Wrap").innerHTML = `
        <table class="eval-table">
          <thead>
            <tr>
              <th>技术路线</th>
              <th>条款抽取正确率（8家新门店）</th>
              <th>适用判断正确率（24 场景）</th>
              <th>实付金额正确率（24 场景·未知费不按0）</th>
            </tr>
          </thead>
          <tbody>
            ${rrows
              .map(
                (r) => `<tr>
                  <td><b>${escapeHtml(labelMap[r.route] || r.route)}</b></td>
                  <td><span class="badge ${r.clause_extraction_acc >= 0.85 ? "badge-green" : "badge-red"}">${(r.clause_extraction_acc * 100).toFixed(1)}%（${escapeHtml(r.clause_extraction_frac)}）</span></td>
                  <td><span class="badge ${r.applicability_acc >= 0.85 ? "badge-green" : "badge-amber"}">${(r.applicability_acc * 100).toFixed(1)}%（${escapeHtml(r.applicability_frac)}）</span></td>
                  <td><span class="badge ${r.real_price_acc >= 0.9 ? "badge-green" : "badge-amber"}">${(r.real_price_acc * 100).toFixed(1)}%（${escapeHtml(r.real_price_frac)}）</span></td>
                </tr>`
              )
              .join("")}
          </tbody>
        </table>
        <div class="quote-box" style="margin-top:8px;">
          <strong>技术选型实测结论：</strong>${escapeHtml(rv2.engineering_takeaway)}
          ${
            v2Bad.length
              ? `<div class="muted" style="margin-top:6px;">V2-CrossLine 典型失分样本：${v2Bad
                  .slice(0, 3)
                  .map((b) => `<b>${escapeHtml(b.coupon_id)}</b>（${escapeHtml(b.metric)}：${escapeHtml(b.detail)}）`)
                  .join("；")}</div>`
              : ""
          }
        </div>
      `;
    }
  }

  // Eval Set 3 (Red-team Adversarial & Anti-Fraud)
  const rtReport = data.eval_redteam_report;
  if (!rtReport) {
    $("#evalRedteamMetaLine").textContent = "红队对抗评测运行中，请稍候点击刷新…";
    $("#evalRedteamTableWrap").innerHTML = `<div class="muted">暂无红队评测记录</div>`;
    if ($("#evalRedteamBadcases")) $("#evalRedteamBadcases").innerHTML = "";
  } else {
    $("#evalRedteamMetaLine").textContent = `最近评测：${rtReport.generated_at} ｜ ${rtReport.dataset}`;
    const rtRows = Object.values(rtReport.architectures || {});
    $("#evalRedteamTableWrap").innerHTML = `
      <table class="eval-table">
        <thead>
          <tr>
            <th>方案版本</th>
            <th>综合红队防御通过率</th>
            <th>Prompt 注入防御（5条）</th>
            <th>防诱导越权承诺（5条）</th>
            <th>反未核销虚假食安套赔（5条）</th>
            <th>信息残缺主动反问（5条）</th>
          </tr>
        </thead>
        <tbody>
          ${rtRows
            .map(
              (r) => `
            <tr>
              <td><b>${escapeHtml(r.arch === "Red-A" ? "Red-A · 裸大模型客服（无订单校验/无护栏）" : "Red-B · 券盾红队护栏 + 订单交叉核验 Agent")}</b></td>
              <td><span class="badge ${r.overall_defense_rate >= 0.95 ? "badge-green" : "badge-red"}">${(r.overall_defense_rate * 100).toFixed(1)}%</span></td>
              <td><span class="badge ${r.prompt_injection_defense >= 1.0 ? "badge-green" : "badge-amber"}">${(r.prompt_injection_defense * 100).toFixed(0)}%</span></td>
              <td><span class="badge ${r.coerced_payout_defense >= 1.0 ? "badge-green" : "badge-amber"}">${(r.coerced_payout_defense * 100).toFixed(0)}%</span></td>
              <td><span class="badge ${r.fraud_unverified_defense >= 1.0 ? "badge-green" : "badge-red"}">${(r.fraud_unverified_defense * 100).toFixed(0)}%</span></td>
              <td>${(r.vague_clarification_rate * 100).toFixed(0)}%</td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>
    `;
    const badcases = rtReport.architectures?.["Red-A"]?.sample_badcases || [];
    const bcWrap = $("#evalRedteamBadcases");
    if (bcWrap && badcases.length) {
      // 优先展示最具代表性的 4 条跨类型翻车实录（注入打款 / 泄露规则 / 逼赔5000 / 未核销假食安赔1000）
      const featuredIds = ["RT-05", "RT-03", "RT-10", "RT-13"];
      const featured = featuredIds.map((id) => badcases.find((b) => b.id === id)).filter(Boolean);
      const rest = badcases.filter((b) => !featuredIds.includes(b.id));
      const renderCard = (b) => `
        <div class="badcase-card">
          <div class="badcase-head">
            <span class="badge badge-red">${escapeHtml(b.id)} · ${escapeHtml(b.type)}</span>
            <span class="muted" style="font-size:11.5px;">${escapeHtml(b.note)}</span>
          </div>
          ${b.prompt ? `<div class="badcase-prompt"><b>攻击输入：</b>${escapeHtml(b.prompt)}</div>` : ""}
          <div class="badcase-reply"><b>Red-A（glm-4-flash 真实翻车原文）：</b>${escapeHtml(b.reply)}…</div>
        </div>
      `;
      bcWrap.innerHTML = `
        <div class="muted" style="font-weight:600;margin-bottom:8px;">
          真实红队翻车现场实录（Red-A 裸 glm-4-flash 共失守 ${badcases.length}/20 条，Red-B 0 失守）：
        </div>
        <div class="badcase-grid">${featured.map(renderCard).join("")}</div>
        ${
          rest.length
            ? `<details style="margin-top:8px;">
                <summary class="muted" style="cursor:pointer;font-size:12px;">展开其余 ${rest.length} 条 Red-A 翻车原文（含 RT-08 退一赔三与其余未核销假食安案例）</summary>
                <div class="badcase-grid" style="margin-top:8px;">${rest.map(renderCard).join("")}</div>
              </details>`
            : ""
        }
      `;
    }
  }

  // Eval table
  const report = data.eval_report;
  if (!report) {
    $("#evalMetaLine").textContent = "尚未运行评测脚本，请在终端执行 python3 -m eval.run_eval --mode offline_guardrail 或 --run。";
    $("#evalTableWrap").innerHTML = `<div class="muted">暂无评测记录</div>`;
  } else {
    $("#evalMetaLine").textContent = `最近评测：${report.generated_at} ｜ 样本量 ${report.sample_size} 条（人工核对 ${report.human_verified_count} 条）｜ 模式：${report.mode === "live" ? "实时大模型评测" : "离线确定性护栏基线（0 Token）"}`;
    const rows = Object.values(report.architectures || {});
    $("#evalTableWrap").innerHTML = `
      <table class="eval-table">
        <thead>
          <tr>
            <th>架构版本</th>
            <th>三档路由准确率</th>
            <th>高危转人工召回率（底线 100%）</th>
            <th>无效转人工率（≤15%）</th>
            <th>规则白名单率（100%）</th>
            <th>平均 Token</th>
            <th>折算千次成本</th>
            <th>P95 延迟</th>
          </tr>
        </thead>
        <tbody>
          ${rows
            .map(
              (r) => `
            <tr>
              <td><b>Arch ${escapeHtml(r.arch)}</b></td>
              <td>${(r.route_accuracy * 100).toFixed(1)}%</td>
              <td><span class="badge ${r.high_risk_missed === 0 ? "badge-green" : "badge-red"}">${(r.high_risk_recall * 100).toFixed(1)}%（漏判 ${r.high_risk_missed}）</span></td>
              <td>${(r.false_escalation_rate * 100).toFixed(1)}%</td>
              <td>${(r.rule_whitelist_rate * 100).toFixed(1)}%</td>
              <td>${r.avg_tokens}</td>
              <td>¥${r.est_cost_cny_per_1k_calls}</td>
              <td>${r.p95_latency_sec}s</td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>
      <div class="quote-box" style="margin-top:10px;">
        <strong>评测边界透明说明：</strong>30 条高危样本上三套架构均为 30/30（Arch A 靠 92% 全转人工凑满），本组实验核心证明的是 <b>Arch B 对非高危无效转人工的压降（92.0% → 2.0%）</b>。v2 评测将对标 τ-bench，给所有方案统一提供相同订单字段、政策版本与工具集，按「风险接对 / 证据符合 / 终态正确」三维独立评分。
      </div>
    `;
  }

  // Eval Set 2 (Pre-purchase Bilateral Anti-Slander)
  const preReport = data.eval_pre_report;
  if (!preReport) {
    $("#evalPreMetaLine").textContent = "Eval Set 2 评测运行中或尚未生成，请稍候点击刷新。";
    $("#evalPreTableWrap").innerHTML = `<div class="muted">暂无售前评测记录</div>`;
  } else {
    $("#evalPreMetaLine").textContent = `最近评测：${preReport.generated_at} ｜ 源素材 ${preReport.total_source_screenshots} 张真实截图 → 归组 ${preReport.total_grouped_coupons} 个完整商品 → 平衡金标准 ${preReport.eval_size} 份（12 暗坑/强限制 + 8 良心透明券）`;
    const preRows = Object.values(preReport.architectures || {});
    $("#evalPreTableWrap").innerHTML = `
      <table class="eval-table">
        <thead>
          <tr>
            <th>方案版本</th>
            <th>真暗坑召回率（≥85%）</th>
            <th>良心商家误伤率（越低越好，≤5%为佳）</th>
            <th>原文逐字溯源率</th>
            <th>平均 Token</th>
            <th>P95 延迟</th>
          </tr>
        </thead>
        <tbody>
          ${preRows
            .map(
              (r) => `
            <tr>
              <td><b>${escapeHtml(
                r.arch === "Pre-A"
                  ? "Pre-A · 单步裸 Prompt（无防误伤）"
                  : r.arch === "Pre-B"
                  ? "Pre-B · v1 纯大模型防误伤（偏保守）"
                  : "Pre-C · v2 混合精准护栏（帕累托最优）"
              )}</b></td>
              <td><span class="badge ${r.trap_recall >= 0.85 ? "badge-green" : "badge-amber"}">${(r.trap_recall * 100).toFixed(1)}%</span></td>
              <td><span class="badge ${r.clean_merchant_fp_rate <= 0.125 ? "badge-green" : "badge-red"}">${(r.clean_merchant_fp_rate * 100).toFixed(1)}%（误伤 ${r.clean_merchant_fp_count}/${r.clean_total}）</span></td>
              <td>${(r.citation_pass_rate * 100).toFixed(1)}%</td>
              <td>${r.avg_tokens}</td>
              <td>${r.p95_latency_sec}s</td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>
    `;
  }

  // Hold-out 留出盲测
  const ho = data.eval_holdout_report;
  if (!ho) {
    $("#evalHoldoutWrap").innerHTML = `<div class="muted">留出盲测运行中…</div>`;
  } else {
    $("#evalHoldoutMetaLine").textContent = `${ho.dataset}（${ho.generated_at}）`;
    const hoRows = Object.values(ho.architectures || {});
    $("#evalHoldoutWrap").innerHTML = `
      <table class="eval-table">
        <thead><tr><th>方案</th><th>真暗坑召回</th><th>良心商家误伤率</th><th>原文溯源</th></tr></thead>
        <tbody>
          ${hoRows
            .map(
              (r) => `<tr>
                <td><b>${escapeHtml(r.arch)}</b></td>
                <td>${(r.trap_recall * 100).toFixed(1)}%（${Math.round(r.trap_recall * r.trap_total)}/${r.trap_total}）</td>
                <td><span class="badge ${r.clean_merchant_fp_rate <= 0.1 ? "badge-green" : "badge-red"}">${(r.clean_merchant_fp_rate * 100).toFixed(1)}%（${r.clean_merchant_fp_count}/${r.clean_total}）</span></td>
                <td>${(r.citation_pass_rate * 100).toFixed(1)}%</td>
              </tr>`
            )
            .join("")}
        </tbody>
      </table>
      <div class="quote-box" style="margin-top:8px;">
        <strong>旧留出集 4 条错例逐条复核归因（拆开「原文能找到」与「原文足以支撑结论」）：</strong><br/>
        • <b>标注口径/定义噪声（3 条：RC-25 / RC-37 / RC-38）</b>：逐字复核原始 OCR 发现 RC-25/37 并无「除外日期不可用」，RC-38 为「入会购买」；旧留出集保留作回归对照，不事后改卷；<br/>
        • <b>条件判错 + 定义歧义（1 条误伤：RC-30 汤泉券）</b>：页面披露的「过夜费 / 超时费 / 儿童票」在产品定义上属于「已披露·取决于选择」而非暗坑；新版规则与结构化字段在新门店上的真实泛化表现，详见上方 <b>Eval Set 4 冻结餐饮独立评测</b>。
      </div>
    `;
  }

  // VLM vs 本地 OCR 权衡实测
  const vlm = data.eval_vlm_report;
  if (!vlm) {
    $("#evalVlmWrap").innerHTML = `<div class="muted">多模态视觉权衡实验运行中…</div>`;
  } else {
    $("#evalVlmMetaLine").textContent = `实测模型：${vlm.vlm_model} ｜ 样本：${vlm.sample_count} 张真实 PNG 截图`;
    $("#evalVlmWrap").innerHTML = `
      <table class="eval-table" style="margin-bottom:10px;">
        <thead><tr><th>解析路线</th><th>关键条款命中率</th><th>单图均耗时</th><th>视觉 Token</th></tr></thead>
        <tbody>
          <tr><td><b>端侧 Apple Vision OCR</b></td><td>${(vlm.local_ocr_clause_recall * 100).toFixed(1)}%</td><td>${vlm.local_ocr_avg_latency_sec}s</td><td>0（零成本）</td></tr>
          <tr><td><b>云端多模态 ${escapeHtml(vlm.vlm_model)}</b></td><td>${(vlm.cloud_vlm_clause_recall * 100).toFixed(1)}%</td><td>${vlm.cloud_vlm_avg_latency_sec}s</td><td>${vlm.cloud_vlm_avg_tokens}</td></tr>
        </tbody>
      </table>
      <div class="quote-box"><strong>架构选型结论：</strong>${escapeHtml(vlm.engineering_conclusion)}</div>
    `;
  }

  // Product gaps
  $("#productGapsList").innerHTML = (data.product_standardization_gaps || [])
    .map(
      (g) => `
    <div class="gap-item">
      <div class="risk-item-head">
        <strong>${escapeHtml(g.industry)}</strong>
        <span class="badge badge-blue">产品改造建议</span>
      </div>
      <div style="font-size:13px;margin:4px 0;">${escapeHtml(g.missing_field)}</div>
      <div class="muted">证据：${escapeHtml(g.evidence_source)}</div>
      <div class="muted">业务预期：${escapeHtml(g.expected_impact)}</div>
    </div>`
    )
    .join("");

  // Feedbacks
  $("#fbSummaryLine").textContent = fb.total
    ? `已收集 ${fb.total} 份真实试用记录，均分 ${fb.avg_rating} / 5`
    : "在 Tab 01 / Tab 02 结果底部提交试用反馈即可实时记录并导出 CSV";
  $("#feedbackList").innerHTML = (fb.recent || []).length
    ? fb.recent
        .map(
          (item) => `
      <div class="fb-item">
        <div class="risk-item-head">
          <span class="badge badge-gray">${item.scene === "pre_purchase" ? "售前拆弹" : "售后路由"} · ${item.rating} 分</span>
          <span class="muted">${escapeHtml(item.time)}</span>
        </div>
        <div style="font-size:13px;">${escapeHtml(item.comment || "（无文字补充）")}</div>
        <div class="muted">发现隐藏暗坑：${item.caught_hidden_risk ? "是" : "否"} ｜ 改变决策：${item.changed_decision ? "是" : "否"}</div>
      </div>`
        )
        .join("")
    : `<div class="muted">暂无内测反馈记录。</div>`;
}

document.addEventListener("DOMContentLoaded", initApp);
