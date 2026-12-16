(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const grid = $("articles");
  const statusEl = $("status");
  const searchInput = $("search");
  const filterBtns = Array.from(document.querySelectorAll("[data-filter]"));
  const pageSize = 24;
  let data = null;
  let filter = "all";
  let query = "";
  let visibleCount = pageSize;
  const TZ = "America/Phoenix";
  const orderCache = new WeakMap();
  const params = new URLSearchParams(location.search);
  const initialFilter = params.get("filter");
  if (initialFilter === "rare" || initialFilter === "research" || initialFilter === "all") {
    filter = initialFilter;
  }
  const rawQuery = params.get("q") || "";
  query = rawQuery.trim().toLowerCase();

  const ORDERS = [
    ["Coleoptera", /\b(coleoptera|beetles?|weevils?)\b/i],
    ["Lepidoptera", /\b(lepidoptera|butterflies|butterfly|moths?)\b/i],
    ["Hymenoptera", /\b(hymenoptera|bees?|wasps?|ants?|sawflies|sawfly)\b/i],
    ["Diptera", /\b(diptera|mosquito(?:e)?s?|midges?|drosophila|fruit flies|fruit fly)\b/i],
    ["Hemiptera", /\b(hemiptera|aphids?|cicadas?|leafhoppers?|planthoppers?|true bugs?)\b/i],
    ["Orthoptera", /\b(orthoptera|crickets?|grasshoppers?|katydids?)\b/i],
    ["Odonata", /\b(odonata|dragonflies|dragonfly|damselflies|damselfly)\b/i],
    ["Trichoptera", /\b(trichoptera|caddisflies|caddisfly)\b/i],
    ["Neuroptera", /\b(neuroptera|lacewings?)\b/i],
    ["Blattodea", /\b(blattodea|cockroaches?|termites?)\b/i],
    ["Mantodea", /\b(mantodea|mantids?|mantises|mantis)\b/i],
    ["Phasmatodea", /\b(phasmida|phasmatodea|stick insects?|walking sticks?)\b/i],
  ];
  const esc = (s) => String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const BLOCK = new Set(["The","This","These","From","With","After","Using","Based","Open","Early","Royal","Journal","Nature","Science","Frontiers","Systematic","Entomology","New","South","North","East","West","September","October","November","December","January","February","March","April","August","June","July","United","Puerto","Costa","Hong","Bee","First","Late","Recent","Global","Molecular","How","Watch","Insect","Research","One","False","Dung","Gene","Spotted","Increasing","In","On","At","By","For","Of","And","A","An","Two","Three","Four","Why","What","When","Where","Scientists","Study","Most","Many","Some","All","Tiny","Giant","Rare","Tribal","High","Long","Deep"]);
  const LATIN_END = /(us|um|ae|ii|ensis|ana|ata|osa|ica|ella|inus|atus|orum|arum|alis|iana|yi|iae|a|is|i)$/;
  const NOT_EPITHET = new Set(["species","and","the","of","from","with","was","are","has","have","that","this","for","in","on","is","may","could","finds","shows","reveals","area","asia","china","india","data","media","extra","via","bacteria","fauna","flora","larva","pupa","antenna","idea","delta","alpha","beta","dna","rna","his","its","genus","subgenus","virus","thus","plus","versus","status","focus","group","relationships","indicates","genetic","diversity","development","history","evidence","behavior","behaviour"]);

  function italicize(text, speciesList) {
    let out = esc(text || "");
    const names = (speciesList || []).map((n) => n.trim().split(/\s+/).slice(0, 2).join(" ")).filter((n) => {
      const w = n.split(/\s+/);
      return w.length === 2 && /^[A-Z][a-z]+$/.test(w[0]) && /^[a-z]{3,}$/.test(w[1]) && LATIN_END.test(w[1]) && !NOT_EPITHET.has(w[1]) && !BLOCK.has(w[0]);
    }).sort((a, b) => b.length - a.length);
    for (const name of names) {
      const e = esc(name).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      out = out.replace(new RegExp(`\\b(${e})\\b`, "g"), "<em>$1</em>");
    }
    out = out.replace(/(^|[\s(])([A-Z][a-z]{2,})\s([a-z]{3,})\b(?![^<]*<\/em>)/g, (m, pre, g, sp, off, str) => {
      if (BLOCK.has(g) || NOT_EPITHET.has(sp) || !LATIN_END.test(sp)) return m;
      if (/<em>[^<]*$/.test(str.slice(0, off + pre.length))) return m;
      return `${pre}<em>${g} ${sp}</em>`;
    });
    out = out.replace(/\b([A-Z]\.\s[a-z]{3,})\b/g, (m, g) => {
      const sp = g.split(/\s/)[1];
      return LATIN_END.test(sp) && !NOT_EPITHET.has(sp) ? `<em>${g}</em>` : m;
    });
    return out;
  }

  const decodeEntities = (s) => String(s ?? "")
    .replace(/&#(\d+);/g, (_, n) => String.fromCodePoint(+n))
    .replace(/&#x([0-9a-f]+);/gi, (_, n) => String.fromCodePoint(parseInt(n, 16)))
    .replace(/&quot;/g, '"')
    .replace(/&apos;/g, "'")
    .replace(/&nbsp;/g, " ")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&amp;/g, "&");

  function cleanTitle(s) {
    return decodeEntities(s).replace(/\s+([,.])/g, "$1").replace(/\(\s+/g, "(").replace(/\s+\)/g, ")").replace(/\s+/g, " ").trim();
  }

  function cleanSummary(s) {
    let t = decodeEntities(s);
    t = t.replace(/"?\s*data-image-caption="[\s\S]*$/, "");
    t = t.replace(/<[^>]+>/g, " ");
    t = t.replace(/\s+([,.])/g, "$1").replace(/\s+/g, " ").trim();
    if (/^(Europe PMC|PubMed)$/i.test(t)) return "";
    if (/^.{0,80}, Volume \d+, Issue \d+/i.test(t) && t.length < 160) return "";
    return t;
  }

  const fmt = (iso, opts) => {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    return new Intl.DateTimeFormat("en-US", { timeZone: TZ, ...opts }).format(d);
  };
  const fmtDate = (iso) => fmt(iso, { year: "numeric", month: "short", day: "numeric" }) || "Date unknown";
  const fmtShort = (iso) => fmt(iso, { month: "short", day: "numeric" }) || "—";
  const fmtUpdated = (iso) => fmt(iso, { month: "short", day: "numeric", year: "numeric" }) || "—";
  const ym = (iso) => {
    const p = new Intl.DateTimeFormat("en-CA", { timeZone: TZ, year: "numeric", month: "2-digit" }).formatToParts(new Date(iso));
    return `${p.find((x) => x.type === "year").value}-${p.find((x) => x.type === "month").value}`;
  };
  const monthKey = (a) => (a.date ? ym(a.date) : "unknown");
  const monthLabel = (key) => {
    if (key === "unknown") return "Date unknown";
    const [y, m] = key.split("-");
    return new Intl.DateTimeFormat("en-US", { month: "long", year: "numeric", timeZone: "UTC" }).format(new Date(Date.UTC(+y, +m - 1, 1)));
  };
  function orderOf(a) {
    if (orderCache.has(a)) return orderCache.get(a);
    const t = a.title || "";
    const rest = `${a.summary || ""} ${(a.species || []).join(" ")}`;
    let name = "";
    for (const blob of [t, `${t} ${rest}`]) {
      for (const [n, re] of ORDERS) if (re.test(blob)) { name = n; break; }
      if (name) break;
    }
    orderCache.set(a, name);
    return name;
  }
  function matches(a) {
    if (filter === "rare" && !a.rare) return false;
    if (filter === "research" && a.rare) return false;
    if (!query) return true;
    return [a.title, a.summary, a.source, orderOf(a), ...(a.species || [])].join(" ").toLowerCase().includes(query);
  }
  const anchorId = (a) => `a-${a.id || ""}`;
  const orig = (a) => `<a class="orig" href="${esc(a.link)}" target="_blank" rel="noopener noreferrer">Original</a>`;
  const link = (a, text) => `<a href="${esc(a.link)}" target="_blank" rel="noopener noreferrer">${text}</a>`;

  function leadHtml(a) {
    const order = orderOf(a);
    const summary = cleanSummary(a.summary);
    return `<article class="lead" id="${esc(anchorId(a))}">
      <p class="lead-label"><span class="tag">${a.rare ? "Latest rare finding" : "Latest"}</span></p>
      <div>
        <h2>${link(a, italicize(cleanTitle(a.title), a.species))}</h2>
        ${summary ? `<p class="excerpt">${italicize(summary, a.species)}</p>` : ""}
        <p class="meta">
          <span class="src">${esc(a.source || "")}</span>
          <a class="when" href="#${esc(anchorId(a))}"><time datetime="${esc(a.date || "")}">${fmtDate(a.date)}</time></a>
          ${a.rare ? '<span class="rare">Rare</span>' : ""}
          ${order ? `<span>${esc(order)}</span>` : ""}
          ${orig(a)}
        </p>
      </div>
    </article>`;
  }

  function rowHtml(a) {
    const order = orderOf(a);
    const summary = cleanSummary(a.summary);
    return `<article class="row" id="${esc(anchorId(a))}">
      <div class="row-date"><a class="when" href="#${esc(anchorId(a))}"><time datetime="${esc(a.date || "")}">${fmtShort(a.date)}</time></a>${a.rare ? '<span class="rare">Rare</span>' : ""}</div>
      <div class="row-main">
        <h3>${link(a, italicize(cleanTitle(a.title), a.species))}</h3>
        ${summary ? `<p class="excerpt">${italicize(summary, a.species)}</p>` : ""}
      </div>
      <div class="row-side"><span class="src">${esc(a.source || "")}</span>${order ? `<span class="order">${esc(order)}</span>` : ""}</div>
    </article>`;
  }

  function syncUrl() {
    const url = new URL(location.href);
    if (filter === "all") url.searchParams.delete("filter");
    else url.searchParams.set("filter", filter);
    if (query) url.searchParams.set("q", query);
    else url.searchParams.delete("q");
    history.replaceState(null, "", url);
  }

  function render(focusAt) {
    if (!data) return;
    const items = data.articles.filter(matches);
    statusEl.textContent = (query || filter !== "all") ? `Showing ${items.length} of ${data.articles.length}` : "";
    if (!items.length) {
      grid.innerHTML = '<p class="empty">No articles match. Try “All” or clear the search.</p>';
      return;
    }
    const lead = (filter !== "research" && items.find((a) => a.rare)) || items[0];
    const rest = items.filter((a) => a !== lead);
    const shown = rest.slice(0, Math.max(0, visibleCount - 1));
    const totals = new Map();
    for (const a of rest) {
      const k = monthKey(a);
      totals.set(k, (totals.get(k) || 0) + 1);
    }
    const groups = [];
    for (const a of shown) {
      const k = monthKey(a);
      const last = groups[groups.length - 1];
      if (!last || last.key !== k) groups.push({ key: k, items: [a] });
      else last.items.push(a);
    }
    const months = groups.map((g) => {
      const total = totals.get(g.key) || g.items.length;
      const c = g.items.length === total ? `${total} ${total === 1 ? "article" : "articles"}` : `${g.items.length} of ${total}`;
      return `<section class="month"><div class="month-head"><h2 class="month-label">${monthLabel(g.key)}</h2><p class="month-count">${c}</p></div><div class="cols" aria-hidden="true"><span>Date</span><span>Article</span><span>Source</span></div>${g.items.map(rowHtml).join("")}</section>`;
    }).join("");
    const shownTotal = 1 + shown.length;
    const more = items.length > shownTotal
      ? `<div class="more-wrap"><button type="button" class="more" id="more">Show earlier articles</button><p class="more-note">${shownTotal} of ${items.length}</p></div>`
      : "";
    grid.innerHTML = leadHtml(lead) + months + more;
    const btn = $("more");
    if (btn) btn.addEventListener("click", () => { visibleCount += pageSize; render(shownTotal); });
    const hash = location.hash.replace(/^#/, "");
    if (hash && !document.getElementById(hash) && visibleCount < items.length + 5) {
      visibleCount = items.length + 5;
      render();
      return;
    }
    if (hash && !focusAt) document.getElementById(hash)?.scrollIntoView();
    if (typeof focusAt === "number") {
      const els = grid.querySelectorAll(".lead, .row");
      const next = els[focusAt] || btn;
      if (next) { next.tabIndex = -1; next.focus(); }
    }
  }

  function setPressed() {
    filterBtns.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.filter === filter)));
  }

  async function load() {
    try {
      const res = await fetch("data/articles.json", { cache: "no-store" });
      if (!res.ok) throw new Error("HTTP " + res.status);
      data = await res.json();
      const arts = data.articles || [];
      arts.sort((a, b) => (b.date || "").localeCompare(a.date || ""));
      const rare = arts.filter((a) => a.rare).length;
      $("f-count").textContent = String(arts.length);
      $("f-rare").textContent = String(rare);
      const dated = arts.map((a) => a.date).filter(Boolean).sort();
      $("f-span").textContent = dated.length
        ? `${fmt(dated[0], { month: "short", year: "numeric" })} – ${fmt(dated[dated.length - 1], { month: "short", year: "numeric" })}`
        : "—";
      $("f-updated").textContent = fmtUpdated(data.updated);
      $("n-all").textContent = String(arts.length);
      $("n-rare").textContent = String(rare);
      $("n-res").textContent = String(arts.length - rare);
      if (rawQuery) searchInput.value = rawQuery;
      setPressed();
      render();
    } catch (err) {
      console.error(err);
      statusEl.textContent = "The article list isn’t available right now. Please try again later.";
    }
  }

  filterBtns.forEach((b) => b.addEventListener("click", () => {
    filter = b.dataset.filter;
    visibleCount = pageSize;
    setPressed();
    syncUrl();
    render();
  }));

  let timer = null;
  searchInput.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      query = searchInput.value.trim().toLowerCase();
      visibleCount = pageSize;
      syncUrl();
      render();
    }, 120);
  });

  load();
})();
