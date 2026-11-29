/* The studio portal's one script (studio-hubd serves it; the page's policy names this file and
   nothing else). Every page works without it: it only adds what a link or a form can't.

     - times in the reader's own zone, kept current
     - an ended session: a time seeks the recording in place, the line being said is marked,
       the strip shows where the recording stands; k / j / l / [ / ] / c
     - a session's card plays a few seconds under the pointer
     - Ctrl+K (or /): go to anything, or press Play, from the keyboard; g then o g s p a
     - the play slots and "the studio changed" without reloading; what's new since last visit

   It never writes markup: everything it shows is built as elements and text. */
(() => {
  "use strict";
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };
  const typing = () => {
    const a = document.activeElement;
    return !!a && (a.tagName === "INPUT" || a.tagName === "TEXTAREA" || a.tagName === "SELECT" || a.isContentEditable);
  };
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const body = document.body;

  // --- small notes at the foot of the window ---------------------------------------------------
  let tray = null;
  function toast(text, action, run, stay) {
    tray = tray || body.appendChild(el("div", "toasts"));
    const t = el("div", "toast");
    t.setAttribute("role", "status");
    t.append(el("span", "", text));
    if (action) {
      const b = el("button", "btn sm go", action);
      b.addEventListener("click", run);
      t.append(b);
    }
    const x = el("button", "btn sm", "Dismiss");
    x.addEventListener("click", () => t.remove());
    t.append(x);
    tray.append(t);
    if (!stay) setTimeout(() => t.remove(), 6000);
    return t;
  }

  // --- times -------------------------------------------------------------------------------------
  function ages() {
    for (const t of $$("time[datetime]")) {
      const d = new Date(t.dateTime);
      if (isNaN(d)) continue;
      const s = (Date.now() - d) / 1000;
      t.textContent = s < 60 ? "just now" : s < 3600 ? `${Math.floor(s / 60)} min ago`
        : s < 86400 ? `${Math.floor(s / 3600)} h ago` : `${Math.floor(s / 86400)} d ago`;
      if (!t.dataset.local) {
        t.title = d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
        t.dataset.local = "1";
      }
    }
  }
  ages();
  setInterval(ages, 30000);

  // --- what's new since the last visit ---------------------------------------------------------
  try {
    const seen = +(sessionStorage.getItem("studio.prev") ?? localStorage.getItem("studio.seen") ?? 0);
    sessionStorage.setItem("studio.prev", String(seen));
    localStorage.setItem("studio.seen", String(Date.now()));
    if (seen) {
      for (const item of $$(".feed li, .work, .rec, .proto-card")) {
        const t = $("time[datetime]", item);
        if (t && new Date(t.dateTime) > seen) t.after(el("span", "new", "new"));
      }
    }
  } catch { /* storage is off: nothing is marked */ }

  // --- an ended session: the recording and its notes ------------------------------------------
  const video = $(".screen video");
  if (video) {
    const seek = (t, play) => {
      video.currentTime = Math.max(0, Math.min(t, video.duration || t));
      if (play) video.play().catch(() => {});
      history.replaceState(null, "", `?t=${Math.floor(video.currentTime)}`);
    };
    document.addEventListener("click", (ev) => {
      const a = ev.target.closest("a[data-t]");
      if (!a || ev.button || ev.ctrlKey || ev.metaKey || ev.shiftKey) return;
      ev.preventDefault();
      seek(+a.dataset.t, true);
    });
    const bars = $$(".marks .bar");
    const heads = bars.map((b) => b.appendChild(el("i", "head")));
    for (const b of bars) {
      b.addEventListener("click", (ev) => {
        if (ev.target.closest("a") || !video.duration) return;
        const r = b.getBoundingClientRect();
        seek((ev.clientX - r.left) / r.width * video.duration, true);
      });
    }
    const aside = $(".theater aside");
    const lists = $$(".lines").map((ol) => $$("li", ol)
      .map((li) => ({ li, t: +($("a[data-t]", li)?.dataset.t ?? NaN) })).filter((x) => !isNaN(x.t)));
    let over = false;
    aside?.addEventListener("pointerenter", () => { over = true; });
    aside?.addEventListener("pointerleave", () => { over = false; });
    const said = lists[0] || [];
    video.addEventListener("timeupdate", () => {
      const t = video.currentTime;
      if (video.duration) for (const h of heads) h.style.left = `${t / video.duration * 100}%`;
      for (const items of lists) {
        let cur = null;
        for (const x of items) {
          if (x.t <= t + 0.25) cur = x; else break;
        }
        for (const x of items) x.li.classList.toggle("on", x === cur);
        // Follow along in the notes, unless the reader is in them, or they aren't beside the recording.
        if (cur && !over && !video.paused && aside && aside.scrollHeight > aside.clientHeight + 4) {
          const top = cur.li.getBoundingClientRect().top - aside.getBoundingClientRect().top;
          if (top < 40 || top > aside.clientHeight - 60) aside.scrollTop += top - aside.clientHeight / 3;
        }
      }
    });
    document.addEventListener("keydown", (ev) => {
      if (typing() || ev.ctrlKey || ev.metaKey || ev.altKey || $("dialog[open]")) return;
      const t = video.currentTime;
      if (ev.key === "k" || (ev.key === " " && document.activeElement === body)) {
        ev.preventDefault();
        if (video.paused) video.play().catch(() => {}); else video.pause();
      } else if (ev.key === "j") seek(t - 5, false);
      else if (ev.key === "l") seek(t + 5, false);
      else if (ev.key === "[" || ev.key === "]") {
        const next = ev.key === "]" ? said.find((x) => x.t > t + 0.5) : [...said].reverse().find((x) => x.t < t - 1.5);
        if (next) seek(next.t, true);
      } else if (ev.key === "c") {
        const link = `${location.origin}${location.pathname}?t=${Math.floor(t)}`;
        navigator.clipboard?.writeText(link).then(() => toast("A link to this moment is on the clipboard."), () => {});
      }
    });
  }

  // --- a session's card plays under the pointer -----------------------------------------------
  if (!calm) {
    for (const card of $$(".rec")) {
      const v = $("video", card);
      if (!v) continue;
      const from = +((v.getAttribute("src") || "").split("#t=")[1] || 0);
      card.addEventListener("pointerenter", () => { v.play().catch(() => {}); });
      card.addEventListener("pointerleave", () => { v.pause(); v.currentTime = from; });
    }
  }

  // --- go to anything ----------------------------------------------------------------------------
  const KINDS = { page: "page", play: "play", mr: "MR", build: "build", game: "game", proto: "prototype", session: "session", term: "cell" };
  let pal = null, box = null, list = null, items = null, shown = [], at = 0;
  const go = (it) => {
    if (it.post && /^\/play\/\d+$/.test(it.post)) {
      const f = body.appendChild(el("form"));
      f.method = "post";
      f.action = it.post;
      f.submit();
    } else if (typeof it.u === "string" && it.u.startsWith("/") && !it.u.startsWith("//")) {
      if (it.k === "term") window.open(it.u, "_blank", "noopener"); else location.href = it.u;
    }
  };
  function draw() {
    const q = box.value.trim().toLowerCase();
    const words = q.split(/\s+/).filter(Boolean);
    const hits = (items || []).filter((it) => {
      const hay = `${KINDS[it.k] || ""} ${it.t} ${it.s || ""}`.toLowerCase();
      return words.every((w) => hay.includes(w));
    });
    hits.sort((a, b) => (b.t.toLowerCase().startsWith(q) ? 1 : 0) - (a.t.toLowerCase().startsWith(q) ? 1 : 0));
    shown = hits.slice(0, 9);
    if (q) shown.push({ k: "find", t: `Search the studio for “${box.value.trim()}”`, s: "titles, revisions, people, and what was said", u: `/search?q=${encodeURIComponent(box.value.trim())}` });
    at = Math.min(at, Math.max(shown.length - 1, 0));
    list.replaceChildren(...shown.map((it, i) => {
      const li = el("li", i === at ? "on" : "");
      li.append(el("span", `kind k-${it.k}`, KINDS[it.k] || "find"), el("span", "t", it.t));
      if (it.s) li.append(el("span", "s", it.s));
      li.addEventListener("click", () => go(it));
      li.addEventListener("pointermove", () => { if (at !== i) { at = i; mark(); } });
      return li;
    }));
    if (!items) list.replaceChildren(el("li", "wait", "Reading the studio…"));
  }
  const mark = () => $$("li", list).forEach((li, i) => li.classList.toggle("on", i === at));
  function palette() {
    if (!pal) {
      pal = body.appendChild(el("dialog", "palette"));
      box = pal.appendChild(el("input"));
      box.type = "search";
      box.placeholder = "Go to a game, an MR, a session… or type play";
      box.setAttribute("aria-label", "Go to");
      box.autocomplete = "off";
      list = pal.appendChild(el("ul"));
      const hint = pal.appendChild(el("p", "hint"));
      for (const [k, what] of [["↑ ↓", "choose"], ["Enter", "go"], ["Esc", "close"], ["?", "all the keys"]]) {
        hint.append(el("kbd", "", k), el("span", "", what));
      }
      box.addEventListener("input", () => { at = 0; draw(); });
      box.addEventListener("keydown", (ev) => {
        if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
          ev.preventDefault();
          at = (at + (ev.key === "ArrowDown" ? 1 : shown.length - 1)) % Math.max(shown.length, 1);
          mark();
          $("li.on", list)?.scrollIntoView({ block: "nearest" });
        } else if (ev.key === "Enter" && shown[at]) {
          ev.preventDefault();
          go(shown[at]);
        }
      });
      pal.addEventListener("click", (ev) => { if (ev.target === pal) pal.close(); });
    }
    if (pal.open) return;
    box.value = "";
    at = 0;
    pal.showModal();
    draw();
    if (!items) {
      fetch("/index.json", { cache: "no-store", redirect: "error" }).then((r) => r.json())
        .then((j) => { items = Array.isArray(j.items) ? j.items : []; draw(); })
        .catch(() => { items = []; draw(); });
    }
  }
  const find = $(".find");
  if (find) find.append(el("kbd", "", navigator.platform.startsWith("Mac") ? "⌘K" : "Ctrl K"));

  // --- the keys ----------------------------------------------------------------------------------
  let keys = null, lead = 0;
  function help() {
    if (!keys) {
      keys = body.appendChild(el("dialog", "palette keys"));
      keys.append(el("h3", "", "Keys"));
      const dl = keys.appendChild(el("dl"));
      const rows = [["Ctrl K  or  /", "Go to anything, or play a build"], ["g then o g s p a", "Overview, Games, Sessions, Prototypes, Activity"],
        ["k  or  Space", "Play or pause a recording"], ["j  l", "Back or on five seconds"], ["[  ]", "The line said before, or next"],
        ["c", "Copy a link to this moment of a recording"], ["?", "This list"]];
      for (const [k, what] of rows) dl.append(el("dt", "", k), el("dd", "", what));
      keys.addEventListener("click", (ev) => { if (ev.target === keys) keys.close(); });
    }
    if (!keys.open) keys.showModal();
  }
  const PLACES = { o: "/", g: "/games", s: "/sessions", p: "/prototypes", a: "/activity" };
  document.addEventListener("keydown", (ev) => {
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "k") {
      ev.preventDefault();
      palette();
      return;
    }
    if (typing() || ev.ctrlKey || ev.metaKey || ev.altKey || $("dialog[open]")) return;
    if (ev.key === "/") { ev.preventDefault(); palette(); }
    else if (ev.key === "?") help();
    else if (Date.now() - lead < 1200 && PLACES[ev.key]) location.href = PLACES[ev.key];
    else if (ev.key === "g") lead = Date.now();
  });

  // --- the studio as it changes ------------------------------------------------------------------
  const stamp = body.dataset.stamp;
  if (stamp) {
    let fails = 0, timer = 0, told = false, pill = null;
    const meter = (j) => {
      const m = $(".slots");
      if (!m || !Array.isArray(j.used)) return;
      $$(".pips i", m).forEach((pip, n) => pip.classList.toggle("on", j.used.includes(n)));
      const n = $(".n", m);
      if (n) n.textContent = `${j.used.length}/${j.slots}`;
      m.title = `${j.used.length} of ${j.slots} play slots in use`;
    };
    const mine = (j) => {
      const s = j.mine;
      if (!s || location.pathname === `/s/${s.id}` || !/^[0-9a-f]{16}$/.test(s.id)) {
        pill?.remove();
        pill = null;
        return;
      }
      if (!pill) {
        pill = el("a", "pill");
        (tray = tray || body.appendChild(el("div", "toasts"))).prepend(pill);
      }
      pill.href = `/s/${s.id}`;
      pill.textContent = `Your session of ${s.game} is ${s.state} on slot s${s.slot}. Open it`;
    };
    const busy = () => {
      let open = false;
      try { open = !!$(":popover-open"); } catch { /* an older browser */ }
      return open || typing() || !!$("dialog[open]") || (video && !video.paused) || !!getSelection()?.toString();
    };
    async function poll() {
      if (!document.hidden) {
        try {
          const r = await fetch("/live.json", { cache: "no-store", redirect: "error" });
          if (!r.ok) throw new Error(String(r.status));
          const j = await r.json();
          fails = 0;
          meter(j);
          mine(j);
          if (j.stamp !== stamp && !told) {
            if (body.dataset.live === "auto" && !busy() && scrollY < 500) { location.reload(); return; }
            told = true;
            toast("The studio changed: something was built, played or published.", "Show it", () => location.reload(), true);
          }
        } catch { fails += 1; }
      }
      timer = setTimeout(poll, fails > 3 ? 60000 : 5000);
    }
    document.addEventListener("visibilitychange", () => { if (!document.hidden) { clearTimeout(timer); poll(); } });
    timer = setTimeout(poll, 5000);
  }
})();
