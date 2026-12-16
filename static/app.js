/* Handlarz – logika PWA */
(() => {
  "use strict";

  const MAX_SIDE = 1600;
  const HISTORY_KEY = "handlarz.history.v1";
  const PREFS_KEY = "handlarz.prefs.v1";
  const CONDITIONS = {
    new_with_tags: "Nowy z metką", new: "Nowy", very_good: "Bardzo dobry", good: "Dobry", fair: "Zadowalający",
  };
  const PLATFORM_NAMES = { vinted: "Vinted", olx: "OLX", ebay: "eBay", etsy: "Etsy" };
  const TITLE_LIMITS = { vinted: 60, olx: 70, ebay: 80, etsy: 140 };

  const $ = (sel) => document.querySelector(sel);
  const DEVICE_KEY = "handlarz.device";
  const CODE_KEY = "handlarz.code";
  const deviceId = (() => {
    let id = localStorage.getItem(DEVICE_KEY);
    if (!id) {
      id = (crypto.randomUUID ? crypto.randomUUID() : Date.now().toString(36) + Math.random().toString(36).slice(2, 12));
      localStorage.setItem(DEVICE_KEY, id);
    }
    return id;
  })();
  const accessHeaders = (code = localStorage.getItem(CODE_KEY) || "") => {
    const h = { "X-Device-Id": deviceId };
    if (code) h["X-Access-Code"] = code;
    return h;
  };
  const errorMessage = (data, status) =>
    typeof data.detail === "string" ? data.detail : data.detail?.message || `Błąd serwera (${status})`;

  const state = {
    quota: null,
    cfg: { free_daily_limit: 5, supporter_daily_limit: 20, supporter_code_days: 30 },
    photos: [],          // {blob, url}
    maxImages: 4,
    prefs: { platform: "vinted", condition: "very_good", market: "PL" },
    result: null,
    thumb: null,
  };

  // ---------- preferencje ----------
  try { Object.assign(state.prefs, JSON.parse(localStorage.getItem(PREFS_KEY) || "{}")); } catch {}
  const savePrefs = () => localStorage.setItem(PREFS_KEY, JSON.stringify(state.prefs));

  // ---------- widoki ----------
  const views = ["captureView", "loadingView", "resultView", "historyView"];
  let lastView = "captureView";
  function show(id) {
    views.forEach((v) => ($("#" + v).hidden = v !== id));
    if (id !== "historyView") lastView = id;
    window.scrollTo({ top: 0, behavior: "instant" in window ? "instant" : "auto" });
  }

  // ---------- toast ----------
  let toastTimer;
  function toast(msg, isError = false) {
    const el = $("#toast");
    el.textContent = msg;
    el.classList.toggle("error", isError);
    el.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("show"), isError ? 5000 : 1600);
  }

  // ---------- kopiowanie ----------
  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.cssText = "position:fixed;opacity:0;top:0";
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand("copy");
      ta.remove();
      return ok;
    }
  }
  function flash(btn, label = "Skopiowano ✓") {
    if (!btn) return;
    const orig = btn.dataset.label || btn.textContent;
    btn.dataset.label = orig;
    btn.classList.add("copied");
    btn.textContent = label;
    setTimeout(() => { btn.classList.remove("copied"); btn.textContent = orig; }, 1300);
  }

  // ---------- zdjęcia ----------
  async function resizeImage(file) {
    try {
      const bmp = await createImageBitmap(file, { imageOrientation: "from-image" });
      const scale = Math.min(1, MAX_SIDE / Math.max(bmp.width, bmp.height));
      const w = Math.round(bmp.width * scale), h = Math.round(bmp.height * scale);
      const canvas = document.createElement("canvas");
      canvas.width = w; canvas.height = h;
      canvas.getContext("2d").drawImage(bmp, 0, 0, w, h);
      bmp.close?.();
      const blob = await new Promise((r) => canvas.toBlob(r, "image/jpeg", 0.85));
      return blob || file;
    } catch {
      return file; // np. HEIC w przeglądarce bez wsparcia – serwer spróbuje sam
    }
  }

  async function makeThumb(blob, size = 160) {
    try {
      const bmp = await createImageBitmap(blob);
      const s = Math.min(bmp.width, bmp.height);
      const c = document.createElement("canvas");
      c.width = c.height = size;
      c.getContext("2d").drawImage(bmp, (bmp.width - s) / 2, (bmp.height - s) / 2, s, s, 0, 0, size, size);
      return c.toDataURL("image/jpeg", 0.7);
    } catch { return null; }
  }

  async function addFiles(fileList) {
    const files = Array.from(fileList || []).filter((f) => f.type.startsWith("image/") || !f.type);
    const free = state.maxImages - state.photos.length;
    if (files.length > free) toast(`Maksymalnie ${state.maxImages} zdjęcia`, true);
    for (const f of files.slice(0, Math.max(0, free))) {
      const blob = await resizeImage(f);
      state.photos.push({ blob, url: URL.createObjectURL(blob) });
    }
    renderPhotos();
  }

  function renderPhotos() {
    const wrap = $("#photos");
    wrap.innerHTML = "";
    state.photos.forEach((p, i) => {
      const div = document.createElement("div");
      div.className = "photo";
      div.innerHTML = `<img alt="Zdjęcie ${i + 1}">` +
        (i === 0 ? '<span class="main-tag">główne</span>' : "") +
        `<button type="button" aria-label="Usuń zdjęcie ${i + 1}">×</button>`;
      div.querySelector("img").src = p.url;
      div.querySelector("button").onclick = () => {
        URL.revokeObjectURL(p.url);
        state.photos.splice(i, 1);
        renderPhotos();
      };
      wrap.appendChild(div);
    });
    const n = state.photos.length;
    $("#hero").hidden = n > 0;
    updateAnalyzeBtn();
    $("#cameraText").textContent = n === 0 ? "Zrób zdjęcie" : n < state.maxImages ? "Dodaj ujęcie" : "Limit zdjęć";
    $("#cameraLabel").classList.toggle("btn-primary", n === 0);
    $("#cameraLabel").classList.toggle("btn-ghost", n > 0);
    $("#analyzeHint").textContent = n === 0
      ? "Dodaj 1–4 zdjęcia: całość, metka, detale, ewentualne wady."
      : n === 1 ? "Wskazówka: zdjęcie metki/etykiety zwiększa trafność rozpoznania."
      : `${n} zdjęcia gotowe.`;
  }

  // ---------- ustawienia ----------
  function initSettings() {
    const seg = $("#platformSeg");
    const setPlatform = (v) => {
      state.prefs.platform = v;
      seg.querySelectorAll("button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.value === v)));
      savePrefs();
    };
    seg.addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      setPlatform(b.dataset.value);
      // Vinted/OLX najczęściej = rynek PL; eBay/Etsy zostawiamy wybór użytkownika.
      if ((b.dataset.value === "olx") && state.prefs.market !== "PL") {
        state.prefs.market = "PL"; $("#marketSelect").value = "PL"; savePrefs();
      }
    });
    setPlatform(state.prefs.platform);

    const chips = $("#conditionChips");
    Object.entries(CONDITIONS).forEach(([k, label]) => {
      const b = document.createElement("button");
      b.type = "button"; b.className = "chip"; b.dataset.value = k; b.setAttribute("role", "radio");
      b.textContent = label;
      chips.appendChild(b);
    });
    const setCond = (v) => {
      state.prefs.condition = v;
      chips.querySelectorAll(".chip").forEach((c) => c.setAttribute("aria-checked", String(c.dataset.value === v)));
      savePrefs();
    };
    chips.addEventListener("click", (e) => { const c = e.target.closest(".chip"); if (c) setCond(c.dataset.value); });
    setCond(state.prefs.condition);

    const market = $("#marketSelect");
    market.value = state.prefs.market;
    market.onchange = () => { state.prefs.market = market.value; savePrefs(); };
  }

  // ---------- analiza ----------
  let stepTimers = [];
  function runSteps() {
    const items = [...document.querySelectorAll("#steps li")];
    items.forEach((li) => li.classList.remove("active", "done"));
    items[0].classList.add("active");
    stepTimers.forEach(clearTimeout);
    stepTimers = [
      setTimeout(() => { items[0].classList.replace("active", "done"); items[1].classList.add("active"); }, 2600),
      setTimeout(() => { items[1].classList.replace("active", "done"); items[2].classList.add("active"); }, 5200),
    ];
    return () => { stepTimers.forEach(clearTimeout); items.forEach((li) => { li.classList.remove("active"); li.classList.add("done"); }); };
  }

  async function analyze() {
    if (!state.photos.length) return;
    const fd = new FormData();
    state.photos.forEach((p, i) => fd.append("images", p.blob, `photo-${i + 1}.jpg`));
    fd.append("platform", state.prefs.platform);
    fd.append("market", state.prefs.market);
    fd.append("condition", state.prefs.condition);
    fd.append("notes", $("#notes").value);

    $("#loadingPhoto").style.backgroundImage = `url(${state.photos[0].url})`;
    show("loadingView");
    const finish = runSteps();
    try {
      const resp = await fetch("/api/analyze", { method: "POST", body: fd, headers: accessHeaders() });
      const data = await resp.json().catch(() => ({}));
      if (resp.status === 429 && data.detail?.quota) {
        stepTimers.forEach(clearTimeout);
        setQuota(data.detail.quota);
        show("captureView");
        $("#limitCard").scrollIntoView({ behavior: "smooth", block: "center" });
        return;
      }
      if (resp.status === 400 && ["invalid_code", "expired_code"].includes(data.detail?.code)) {
        localStorage.removeItem(CODE_KEY);
        loadQuota();
      }
      if (!resp.ok) throw new Error(errorMessage(data, resp.status));
      finish();
      if (data.quota) setQuota(data.quota);
      state.thumb = await makeThumb(state.photos[0].blob);
      state.result = data;
      saveHistory(data, state.thumb);
      await new Promise((r) => setTimeout(r, 250));
      renderResult(data, state.thumb);
      show("resultView");
    } catch (err) {
      stepTimers.forEach(clearTimeout);
      show("captureView");
      toast(navigator.onLine ? err.message : "Brak połączenia z internetem", true);
    }
  }

  // ---------- formatowanie ----------
  const fmt = (v, cur) => v == null ? "—" : new Intl.NumberFormat("pl-PL", {
    style: "currency", currency: cur, maximumFractionDigits: v >= 100 ? 0 : 2, minimumFractionDigits: 0,
  }).format(v);

  function tagsText(tags, platform) {
    if (platform === "vinted") return tags.map((t) => "#" + t.replace(/\s+/g, "")).join(" ");
    return tags.join(", ");
  }

  function renderRange(el, kind, rng, cur, scaleMax, rec) {
    el.className = "range " + kind;
    const label = kind === "used" ? "Używane" : "Nowe";
    if (!rng || rng.median == null) {
      el.innerHTML = `<div class="range-label"><span>${label}</span></div><div class="range-empty">Brak danych</div>`;
      return;
    }
    const pct = (v) => Math.max(0, Math.min(100, (v / scaleMax) * 100));
    const lo = rng.low ?? rng.median, hi = rng.high ?? rng.median;
    const samples = rng.samples ? ` · ${rng.samples} ofert` : "";
    el.innerHTML = `
      <div class="range-label"><span>${label}</span><span>${fmt(lo, cur)} – ${fmt(hi, cur)}${samples}</span></div>
      <div class="range-track">
        <div class="range-fill" style="left:${pct(lo)}%;width:${Math.max(1.5, pct(hi) - pct(lo))}%"></div>
        <div class="range-median" style="left:${pct(rng.median)}%" title="Mediana ${fmt(rng.median, cur)}"></div>
        ${rec != null ? `<div class="range-rec" style="left:${pct(rec)}%" title="Rekomendowana"></div>` : ""}
      </div>`;
  }

  function renderResult(data, thumb) {
    const { identification: id, listing, pricing: pr, platform } = data;
    const cur = pr.currency;

    $("#resThumb").src = thumb || "/icons/icon.svg";
    $("#resCategory").textContent = id.category || "";
    $("#resName").textContent = id.name;
    const conf = Math.round((id.confidence ?? 0) * 100);
    const confEl = $("#resConfidence");
    confEl.className = "confidence" + (conf < 60 ? " low" : "");
    confEl.innerHTML = `<span class="bar"><i style="width:${conf}%"></i></span> pewność ${conf}%` +
      (conf < 60 ? " – sprawdź nazwę lub dodaj zdjęcie metki" : "");

    const attrs = $("#resAttrs");
    attrs.innerHTML = "";
    const allAttrs = { ...(id.brand ? { marka: id.brand } : {}), ...(id.model ? { model: id.model } : {}), ...id.attributes };
    Object.entries(allAttrs).forEach(([k, v]) => {
      const s = document.createElement("span");
      s.className = "attr";
      s.innerHTML = "<b></b> ";
      s.querySelector("b").textContent = k + ":";
      s.append(v);
      attrs.appendChild(s);
    });

    $("#resPrice").textContent = fmt(pr.recommended, cur);
    $("#resQuick").textContent = pr.quick_sale ? `Szybka sprzedaż: ${fmt(pr.quick_sale, cur)}` : "";
    const scaleMax = Math.max(pr.new?.high || 0, pr.used?.high || 0, pr.recommended || 0) * 1.08 || 1;
    renderRange($("#rangeUsed"), "used", pr.used, cur, scaleMax, pr.recommended);
    renderRange($("#rangeNew"), "new", pr.new, cur, scaleMax, null);
    const methodLabel = { web: "Dane z sieci", mixed: "Sieć + AI", ai_estimate: "Szacunek AI", none: "Brak danych" }[pr.method];
    $("#resRationale").innerHTML = `<span class="method ${pr.method}">${methodLabel}</span>`;
    $("#resRationale").append(pr.rationale || "");

    const srcWrap = $("#resSourcesWrap"), srcList = $("#resSources");
    srcList.innerHTML = "";
    srcWrap.hidden = !pr.sources?.length;
    $("#resSourcesSummary").textContent = `Źródła cen (${pr.sources?.length || 0})`;
    (pr.sources || []).forEach((s) => {
      const li = document.createElement("li");
      const a = document.createElement(s.link ? "a" : "span");
      if (s.link) { a.href = s.link; a.target = "_blank"; a.rel = "noopener"; }
      a.textContent = s.title + " ";
      const small = document.createElement("small");
      small.textContent = `${s.kind === "new" ? "nowy" : "używ."} · ${s.source}`;
      a.appendChild(small);
      const price = document.createElement("span");
      price.textContent = fmt(s.price, cur);
      li.append(a, price);
      srcList.appendChild(li);
    });

    const title = $("#resTitle");
    title.value = listing.title;
    const updateCount = () => {
      const lim = TITLE_LIMITS[platform];
      $("#titleCount").textContent = `${title.value.length}/${lim}`;
      $("#titleCount").style.color = title.value.length > lim ? "var(--warn)" : "";
    };
    title.oninput = updateCount;
    updateCount();
    $("#resDesc").value = listing.description;

    const tagsEl = $("#resTags");
    tagsEl.innerHTML = "";
    listing.tags.forEach((t) => {
      const b = document.createElement("button");
      b.type = "button"; b.className = "tag";
      b.textContent = platform === "vinted" ? "#" + t.replace(/\s+/g, "") : t;
      b.onclick = async () => { if (await copyText(b.textContent)) flash(b, "✓ " + b.textContent); };
      tagsEl.appendChild(b);
    });

    $("#resMeta").textContent =
      `${PLATFORM_NAMES[platform]} · ${CONDITIONS[data.condition]} · ${data.market} · ` +
      `${(data.elapsed_ms / 1000).toFixed(1)} s · silnik: ${data.provider}`;
    $("#shareBtn").hidden = !navigator.share;
  }

  function currentListingText(kind) {
    const r = state.result;
    if (!r) return "";
    const title = $("#resTitle").value.trim();
    const desc = $("#resDesc").value.trim();
    const tags = tagsText(r.listing.tags, r.platform);
    const price = r.pricing.recommended != null ? String(r.pricing.recommended).replace(".", ",") : "";
    switch (kind) {
      case "title": return title;
      case "description": return r.platform === "vinted" ? `${desc}\n\n${tags}` : desc;
      case "tags": return tags;
      case "price": return price;
      default:
        return [title, "", desc, "", tags, "", price ? `Cena: ${fmt(r.pricing.recommended, r.pricing.currency)}` : ""]
          .join("\n").trim();
    }
  }

  // ---------- historia ----------
  function loadHistory() {
    try { return JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]"); } catch { return []; }
  }
  function saveHistory(data, thumb) {
    const list = loadHistory();
    list.unshift({ at: Date.now(), thumb, data });
    try { localStorage.setItem(HISTORY_KEY, JSON.stringify(list.slice(0, 25))); } catch {}
  }
  function renderHistory() {
    const list = loadHistory();
    const ul = $("#historyList");
    ul.innerHTML = "";
    $("#historyEmpty").hidden = list.length > 0;
    $("#historyClear").hidden = list.length === 0;
    list.forEach((h) => {
      const li = document.createElement("li");
      const b = document.createElement("button");
      b.innerHTML = `<img alt=""><span><span class="h-title"></span><span class="h-meta"></span></span><span class="h-price"></span>`;
      b.querySelector("img").src = h.thumb || "/icons/icon.svg";
      b.querySelector(".h-title").textContent = h.data.listing.title;
      b.querySelector(".h-meta").textContent =
        `${PLATFORM_NAMES[h.data.platform]} · ${new Date(h.at).toLocaleDateString("pl-PL", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}`;
      b.querySelector(".h-price").textContent = fmt(h.data.pricing.recommended, h.data.pricing.currency);
      b.onclick = () => { state.result = h.data; renderResult(h.data, h.thumb); show("resultView"); };
      li.appendChild(b);
      ul.appendChild(li);
    });
  }

  // ---------- zdarzenia ----------
  function bind() {
    $("#cameraInput").onchange = (e) => { addFiles(e.target.files); e.target.value = ""; };
    $("#galleryInput").onchange = (e) => { addFiles(e.target.files); e.target.value = ""; };
    $("#cameraLabel").addEventListener("click", (e) => {
      if (state.photos.length >= state.maxImages) { e.preventDefault(); toast(`Maksymalnie ${state.maxImages} zdjęcia`, true); }
    });
    $("#analyzeBtn").onclick = analyze;

    document.addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-copy]");
      if (!btn) return;
      const text = currentListingText(btn.dataset.copy);
      if (text && await copyText(text)) flash(btn);
      else toast("Nie udało się skopiować", true);
    });

    $("#shareBtn").onclick = () => navigator.share({ title: $("#resTitle").value, text: currentListingText("all") }).catch(() => {});
    $("#newBtn").onclick = () => {
      state.photos.forEach((p) => URL.revokeObjectURL(p.url));
      state.photos = [];
      $("#notes").value = "";
      renderPhotos();
      show("captureView");
      // od razu otwórz aparat – kluczowe dla seryjnego wystawiania
      $("#cameraInput").click();
    };
    $("#historyBtn").onclick = () => { renderHistory(); show("historyView"); };
    $("#historyClose").onclick = () => show(lastView);
    $("#historyClear").onclick = () => { localStorage.removeItem(HISTORY_KEY); renderHistory(); };
  }

  // ---------- wsparcie twórcy ----------
  // Po kliknięciu "Postaw kawę" przez 30 dni karta jest spokojniejsza (podziękowanie zamiast prośby).
  const SUPPORT_KEY = "handlarz.supported.at";
  function refreshSupport() {
    const at = Number(localStorage.getItem(SUPPORT_KEY) || 0);
    const plan = state.quota?.plan || "free";
    const thanks = plan === "supporter" || Date.now() - at < 30 * 24 * 3600 * 1000;
    const card = $("#supportCard");
    card.hidden = plan === "creator";
    card.classList.toggle("thanks", thanks);
    card.querySelector("strong").textContent = thanks ? "Dzięki za wsparcie! ☕" : "Handlarz zaoszczędził Ci czas?";
    card.querySelector(".support-copy span").textContent = thanks
      ? "Twoja kawa pomaga rozwijać aplikację."
      : `Aplikację tworzy Menel Records. Postaw kawę, a w podziękowaniu dostaniesz kod na ${state.cfg.supporter_daily_limit} ogłoszeń dziennie.`;
  }

  // ---------- limity ----------
  function updateAnalyzeBtn() {
    const exhausted = state.quota && state.quota.remaining === 0;
    $("#analyzeBtn").disabled = state.photos.length === 0 || exhausted;
  }

  const fmtDay = (iso) => new Date(iso.length === 10 ? iso + "T12:00:00" : iso)
    .toLocaleDateString("pl-PL", { day: "numeric", month: "long" });

  function setQuota(q) {
    state.quota = q;
    const line = $("#quotaLine"), text = $("#quotaText");
    line.hidden = false;
    text.innerHTML = "";
    const pill = document.createElement("span");
    pill.className = "pill";
    if (q.plan === "creator") {
      pill.textContent = "Tryb twórcy · bez limitu";
    } else {
      pill.textContent = `Pozostało dziś: ${q.remaining} z ${q.limit}`;
      pill.classList.toggle("low", q.remaining <= 1);
    }
    text.appendChild(pill);
    if (q.plan === "supporter" && q.expires) text.append(` · kod ważny do ${fmtDay(q.expires)}`);
    $("#quotaCodeBtn").textContent = q.plan === "free" ? "Mam kod" : "Zmień kod";

    // karta wyczerpanego limitu
    const card = $("#limitCard");
    const exhausted = q.remaining === 0;
    card.hidden = !exhausted;
    if (exhausted) {
      const supporter = q.plan === "supporter";
      $("#limitTitle").textContent = supporter
        ? `Wykorzystano dzisiejsze ${q.limit} ogłoszeń z kodem`
        : `Wykorzystano dzisiejsze ${q.limit} darmowych ogłoszeń`;
      $("#limitText").textContent = supporter
        ? "Dzięki, że wspierasz Handlarza! Limit odnowi się o północy."
        : `Potrzebujesz więcej? Postaw kawę na Buy Coffee i wesprzyj twórcę aplikacji. W podziękowaniu dostaniesz kod na ${state.cfg.supporter_daily_limit} ogłoszeń dziennie przez ${state.cfg.supporter_code_days} dni.`;
      $("#limitSteps").hidden = supporter;
      card.querySelector("[data-open-code]").hidden = supporter;
      $("#limitReset").textContent = "Darmowy limit odnowi się o północy.";
      $("#limitReset").hidden = supporter;
    }
    $("#analyzeHint").hidden = exhausted;
    updateAnalyzeBtn();
    refreshSupport();
  }

  async function loadQuota(code) {
    const resp = await fetch("/api/quota", { headers: accessHeaders(code) });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      const err = new Error(errorMessage(data, resp.status));
      err.code = data.detail?.code;
      throw err;
    }
    setQuota(data);
    return data;
  }

  // ---------- okno "Mam kod" ----------
  function openCodeDialog() {
    const dlg = $("#codeDialog");
    const saved = localStorage.getItem(CODE_KEY);
    $("#codeInput").value = "";
    $("#codeError").hidden = true;
    $("#codeRemove").hidden = !saved;
    $("#codeDialogInfo").textContent = saved
      ? (state.quota?.plan === "creator" ? "Na tym urządzeniu działa tryb twórcy. Możesz wpisać inny kod." : "Na tym urządzeniu zapisany jest kod wsparcia. Możesz wpisać nowy.")
      : `Kod wsparcia (${state.cfg.supporter_daily_limit} ogłoszeń dziennie) dostaniesz po postawieniu kawy twórcy aplikacji.`;
    if (dlg.showModal) dlg.showModal(); else dlg.setAttribute("open", "");
    setTimeout(() => $("#codeInput").focus(), 50);
  }
  function closeCodeDialog() {
    const dlg = $("#codeDialog");
    if (dlg.close) dlg.close(); else dlg.removeAttribute("open");
  }
  async function saveCode(e) {
    e.preventDefault();
    const code = $("#codeInput").value.trim();
    if (!code) { $("#codeError").textContent = "Wpisz kod."; $("#codeError").hidden = false; return; }
    $("#codeSave").disabled = true;
    try {
      const q = await loadQuota(code);
      localStorage.setItem(CODE_KEY, code);
      closeCodeDialog();
      toast(q.plan === "creator" ? "Tryb twórcy włączony – bez limitu" : `Kod aktywny: ${q.limit} ogłoszeń dziennie do ${fmtDay(q.expires)}`);
    } catch (err) {
      $("#codeError").textContent = err.message;
      $("#codeError").hidden = false;
    } finally {
      $("#codeSave").disabled = false;
    }
  }
  document.addEventListener("click", (e) => {
    if (e.target.closest("[data-support]")) {
      localStorage.setItem(SUPPORT_KEY, String(Date.now()));
      setTimeout(refreshSupport, 500);
    }
  });

  async function loadConfig() {
    try {
      const cfg = await (await fetch("/api/config")).json();
      state.maxImages = cfg.max_images || 4;
      Object.assign(state.cfg, cfg);
      if (cfg.support_url) document.querySelectorAll("[data-support]").forEach((a) => (a.href = cfg.support_url));
      if (!cfg.codes_enabled) document.querySelectorAll("[data-open-code]").forEach((b) => (b.hidden = true));
      refreshSupport();
      const badge = $("#providerBadge");
      badge.hidden = false;
      if (cfg.provider === "demo") { badge.textContent = "tryb demo"; badge.classList.add("demo"); }
      else { badge.textContent = cfg.web_prices ? "AI + ceny z sieci" : "AI"; }
    } catch {}
  }

  document.addEventListener("click", (e) => { if (e.target.closest("[data-open-code]")) openCodeDialog(); });
  $("#codeForm").addEventListener("submit", saveCode);
  $("#codeCancel").onclick = closeCodeDialog;
  $("#codeRemove").onclick = () => {
    localStorage.removeItem(CODE_KEY);
    closeCodeDialog();
    loadQuota().catch(() => {});
    toast("Kod usunięty z tego urządzenia");
  };

  initSettings();
  bind();
  refreshSupport();
  renderPhotos();
  loadConfig();
  loadQuota().catch((err) => {
    // zapisany kod wygasł lub jest nieprawidłowy → wracamy do planu darmowego
    if (err.code === "invalid_code" || err.code === "expired_code") {
      localStorage.removeItem(CODE_KEY);
      toast(err.message, true);
      loadQuota().catch(() => {});
    }
  });

  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => navigator.serviceWorker.register("/sw.js").catch(() => {}));
  }
})();
