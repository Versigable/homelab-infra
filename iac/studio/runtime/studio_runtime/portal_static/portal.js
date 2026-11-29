/* The studio portal's one script (studio-hubd serves it; the page's policy names this file and
   nothing else). Every page works without it: it only adds what a link or a form can't.

     - times in the reader's own zone, kept current
     - an ended session: a time seeks the recording in place, the line being said is marked,
       the strip shows where the recording stands; k / j / l / [ / ] / c
     - a session's card plays a few seconds under the pointer
     - Ctrl+K (or /): go to anything, or press Play, from the keyboard; g then o g s p a
     - the play slots and "the studio changed" without reloading; what's new since last visit
     - your own session: a strip with the way back and End on every page as it starts and ends
     - a running session's page: the keyboard goes to the game, the full screen, how long it has
       run, and the session's own page the moment it ends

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
  const KINDS = { page: "page", play: "play", mr: "MR", build: "build", game: "game", proto: "prototype", session: "session", term: "cell",
    mine: "playing", end: "end" };
  let pal = null, box = null, list = null, items = null, shown = [], at = 0;
  const go = (it) => {
    if (it.post && /^\/(play\/\d+|s\/[0-9a-f]{16}\/end)$/.test(it.post)) {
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
        if (ev.key === "Escape") {          // one Esc closes it, typed-in or not
          ev.preventDefault();
          pal.close();
        } else if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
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

  // --- a running session: the stream in this page, over the studio's bar -----------------------
  const stream = $("iframe.stream");
  if (stream) {
    // The game takes the keyboard: when the stream loads, and again after anything on the bar.
    const hand = () => { if (!$("dialog[open]")) stream.focus(); };
    stream.addEventListener("load", hand);
    hand();
    $(".gamebar")?.addEventListener("click", (ev) => { if (!ev.target.closest("a, form")) hand(); });
    document.addEventListener("keydown", (ev) => {
      if (document.activeElement === body && !ev.ctrlKey && !ev.metaKey) hand();
    });
    // The full screen: the page's own, with the bar put away. Where the browser can hold Esc for
    // the page (it then says how to leave), Esc goes to the game.
    const full = $("[data-act=full]");
    if (full && document.fullscreenEnabled) {
      full.hidden = false;
      if (navigator.keyboard?.lock) full.title = "The game fills the screen, and Esc goes to the game. Hold Esc to come back.";
      full.addEventListener("click", () => {
        if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
        else {
          document.documentElement.requestFullscreen()
            .then(() => navigator.keyboard?.lock?.(["Escape"])).catch(() => {});
        }
      });
      document.addEventListener("fullscreenchange", () => {
        if (!document.fullscreenElement) navigator.keyboard?.unlock?.();
        hand();
      });
    }
    // How long it has run; near its end, how long is left.
    const run = $(".elapsed[data-since]");
    const since = run ? new Date(run.dataset.since) : NaN, ends = run ? new Date(run.dataset.ends) : NaN;
    const mmss = (s) => {
      s = Math.max(0, Math.floor(s));
      const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), ss = String(s % 60).padStart(2, "0");
      return h ? `${h}:${String(m).padStart(2, "0")}:${ss}` : `${m}:${ss}`;
    };
    const tick = () => {
      const left = (ends - Date.now()) / 1000;
      const soon = left < 300;
      run.textContent = soon ? ` · ends in ${mmss(left)}` : ` · ${mmss((Date.now() - since) / 1000)}`;
      run.parentElement.classList.toggle("soon", soon);
    };
    if (run && !isNaN(since) && !isNaN(ends)) {
      tick();
      setInterval(tick, 1000);
    }
  }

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
    // Beside a running game, a stray letter mustn't leave the page: the keys below are off there.
    if (stream || typing() || ev.ctrlKey || ev.metaKey || ev.altKey || $("dialog[open]")) return;
    if (ev.key === "/") { ev.preventDefault(); palette(); }
    else if (ev.key === "?") help();
    else if (Date.now() - lead < 1200 && PLACES[ev.key]) location.href = PLACES[ev.key];
    else if (ev.key === "g") lead = Date.now();
  });

  // --- the studio as it changes ------------------------------------------------------------------
  const stamp = body.dataset.stamp;
  if (stamp) {
    let fails = 0, timer = 0, told = false;
    const meter = (j) => {
      const m = $(".slots");
      if (!m || !Array.isArray(j.used)) return;
      $$(".pips i", m).forEach((pip, n) => pip.classList.toggle("on", j.used.includes(n)));
      const n = $(".n", m);
      if (n) n.textContent = `${j.used.length}/${j.slots}`;
      m.title = `${j.used.length} of ${j.slots} play slots in use`;
    };
    // The strip under the frame's top (the page draws it when it's loaded during a session):
    // here it appears when a session starts elsewhere, follows its state, and goes when it ends.
    const mine = (j) => {
      const s = j.mine, top = $(".frametop");
      let strip = $(".nowplaying");
      if (!top || !s || location.pathname === `/s/${s.id}` || !/^[0-9a-f]{16}$/.test(s.id)) {
        strip?.remove();
        return;
      }
      if (strip && strip.dataset.sid !== s.id) {
        strip.remove();
        strip = null;
      }
      if (!strip) {
        strip = el("aside", "nowplaying");
        strip.dataset.sid = s.id;
        strip.setAttribute("aria-label", "Your session");
        const what = el("span", "what", "Your session: ");
        what.append(el("strong", "", String(s.game)), " is ", el("span", "state"), ` on slot s${+s.slot}`);
        const back = el("a", "btn sm go");
        back.href = `/s/${s.id}`;
        const end = el("form");
        end.method = "post";
        end.action = `/s/${s.id}/end`;
        end.append(el("button", "btn sm end", "End session"));
        strip.append(el("span", "lamp"), what, back, end);
        top.append(strip);
      }
      const state = $(".state", strip), back = $("a.btn", strip);
      if (state && back && state.textContent !== s.state) {
        state.textContent = String(s.state);
        const label = s.state === "live" ? "Back to the game" : "Open it";
        const text = [...back.childNodes].find((n) => n.nodeType === 3);
        if (text) text.textContent = label; else back.append(label);
      }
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
          if (stream) {
            // The session ended (its person, the idle limit, the cap, the Forge): its own page
            // now has the reason and the recording. Nothing else interrupts a game.
            const s = j.mine;
            if (!s || s.id !== stream.dataset.sid || s.state !== "live") { location.replace(location.pathname); return; }
          } else if (j.stamp !== stamp && !told) {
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
