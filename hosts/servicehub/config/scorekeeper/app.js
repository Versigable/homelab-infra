(function () {
  'use strict';

  const P = window.ScoreParser;
  const STORE_KEY = 'scorekeeper.v1';
  const HISTORY_MAX = 100;
  const ARM_MS = 8000;      // after a bare wake word, how long the next phrase counts as a command
  const RELEASE_MS = 2000;  // after letting go of the button, how long a late result still counts

  const $ = (id) => document.getElementById(id);

  // ---------- state ----------
  let state = { players: [], history: [], nextId: 1, settings: { wakeWord: 'scorekeeper', speak: true } };
  try {
    const saved = JSON.parse(localStorage.getItem(STORE_KEY) || 'null');
    if (saved && Array.isArray(saved.players)) {
      state = Object.assign(state, saved);
      state.settings = Object.assign({ wakeWord: 'scorekeeper', speak: true }, saved.settings || {});
    }
  } catch (e) { /* start fresh */ }

  function save() {
    try { localStorage.setItem(STORE_KEY, JSON.stringify(state)); } catch (e) { /* storage full or blocked */ }
  }

  function fmt(n) {
    return String(Math.round(n * 100) / 100);
  }

  // Every change records the scores as they were before it, so undo is exact.
  function remember(label) {
    state.history.push({ label, at: Date.now(), players: JSON.stringify(state.players) });
    if (state.history.length > HISTORY_MAX) state.history.shift();
  }

  // ---------- actions ----------
  let flashId = null;

  function changeScore(player, mode, amount) {
    const before = player.score;
    const after = Math.round((mode === 'set' ? amount : before + amount) * 100) / 100;
    const label = mode === 'set'
      ? `${player.name} set to ${fmt(after)}`
      : `${player.name} ${amount < 0 ? '−' : '+'}${fmt(Math.abs(amount))} → ${fmt(after)}`;
    remember(label);
    player.score = after;
    flashId = player.id;
    done(label, `${player.name}, ${fmt(after)}`);
  }

  function addPlayers(names) {
    const fresh = [];
    for (const raw of names) {
      const name = raw.trim().slice(0, 30);
      if (!name) continue;
      if (state.players.some((p) => P.nameKey(p.name) === P.nameKey(name))) continue;
      fresh.push(name);
    }
    if (!fresh.length) return note('That player is already on the board', true);
    remember(`Added ${fresh.join(', ')}`);
    for (const name of fresh) state.players.push({ id: state.nextId++, name, score: 0 });
    done(`Added ${fresh.join(', ')}`, `Added ${fresh.join(' and ')}`);
    return fresh;
  }

  function removePlayer(player) {
    remember(`Removed ${player.name}`);
    state.players = state.players.filter((p) => p.id !== player.id);
    done(`Removed ${player.name}`, `Removed ${player.name}`);
  }

  function resetScores() {
    if (!state.players.length) return;
    remember('Scores reset');
    for (const p of state.players) p.score = 0;
    done('Scores reset to 0', 'Scores reset');
  }

  function undo() {
    const last = state.history.pop();
    if (!last) return note('Nothing to undo', true);
    state.players = JSON.parse(last.players);
    done(`Undid: ${last.label}`, 'Undone');
  }

  function readScores(player) {
    if (!state.players.length) return note('No players yet', true);
    const list = player ? [player] : state.players.slice().sort((a, b) => b.score - a.score);
    const text = list.map((p) => `${p.name} ${fmt(p.score)}`).join(', ');
    note(text);
    say(text, true);
  }

  function done(label, spoken) {
    hidePick();
    save();
    render();
    note(label);
    say(spoken);
  }

  // Runs a typed or spoken phrase. `alts` are alternative transcripts, best first.
  function runCommand(alts) {
    let unknown = null;
    for (const text of alts) {
      const action = P.parse(text, state.players);
      if (!action) continue;
      if (action.type === 'unknownPlayer') { unknown = unknown || action; continue; }
      return perform(action);
    }
    if (unknown) return askWho(unknown);
    note(`Didn't understand: “${alts[0] || ''}”`, true);
    return false;
  }

  function perform(a) {
    if (a.type === 'change') changeScore(a.player, a.mode, a.amount);
    else if (a.type === 'undo') undo();
    else if (a.type === 'read') readScores(a.player);
    else if (a.type === 'reset') resetScores();
    else if (a.type === 'addPlayers') addPlayers(a.names);
    else if (a.type === 'removePlayer') removePlayer(a.player);
    return true;
  }

  // The name wasn't recognised: nothing is changed until someone taps who was meant.
  function askWho(a) {
    if (a.mode === 'remove') return note(`No player called “${a.heard}”`, true);
    const what = a.mode === 'set' ? `Set to ${fmt(a.amount)}` : `${a.amount < 0 ? '−' : '+'}${fmt(Math.abs(a.amount))}`;
    $('pickText').textContent = a.heard ? `${what} for who? Heard “${a.heard}”.` : `${what} for who?`;
    const chips = $('pickChips');
    chips.textContent = '';
    for (const p of state.players) {
      chips.appendChild(button(p.name, () => changeScore(p, a.mode, a.amount)));
    }
    if (a.heard) {
      const name = P.titleCase(a.heard);
      const b = button(`New player “${name}”`, () => {
        const added = addPlayers([name]);
        const p = added && state.players.find((x) => x.name === added[0]);
        if (p) changeScore(p, a.mode, a.amount);
      });
      b.className = 'new';
      chips.appendChild(b);
    }
    const cancel = button('Cancel', hidePick);
    cancel.className = 'new';
    chips.appendChild(cancel);
    $('pick').hidden = false;
    note('Who was that for?', true);
    say('Who?');
    return false;
  }

  function hidePick() { $('pick').hidden = true; }

  // ---------- rendering ----------
  function button(text, onClick) {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = text;
    b.addEventListener('click', onClick);
    return b;
  }

  function render() {
    const board = $('board');
    board.textContent = '';
    const top = state.players.length > 1 ? Math.max(...state.players.map((p) => p.score)) : null;
    const allEqual = state.players.every((p) => p.score === top);

    for (const p of state.players) {
      const card = document.createElement('div');
      card.className = 'card' + (top !== null && !allEqual && p.score === top ? ' lead' : '');

      const name = document.createElement('div');
      name.className = 'name';
      name.textContent = p.name;

      const score = button(fmt(p.score), () => {
        const v = prompt(`Change ${p.name}'s score by (for example 15 or -3):`);
        if (v === null) return;
        const n = parseFloat(v.replace(/\s/g, ''));
        if (Number.isFinite(n) && n !== 0) changeScore(p, 'add', n);
      });
      score.className = 'score';

      const row = document.createElement('div');
      row.className = 'row';
      row.appendChild(button('−', () => changeScore(p, 'add', -1)));
      row.appendChild(button('+', () => changeScore(p, 'add', 1)));

      card.append(name, score, row);
      board.appendChild(card);

      if (p.id === flashId) {
        card.classList.add('flash');
        setTimeout(() => card.classList.remove('flash'), 80);
      }
    }
    flashId = null;

    const add = button('+ Player', () => {
      const v = prompt('Player name:');
      if (v && v.trim()) addPlayers([v]);
    });
    add.className = 'card add';
    board.appendChild(add);

    $('empty').hidden = state.players.length > 0;
    $('undoBtn').disabled = state.history.length === 0;
    renderMenu();
  }

  function renderMenu() {
    const list = $('playerList');
    list.textContent = '';
    for (const p of state.players) {
      const li = document.createElement('li');
      const span = document.createElement('span');
      span.textContent = `${p.name} · ${fmt(p.score)}`;
      li.append(span, button('Remove', () => removePlayer(p)));
      list.appendChild(li);
    }

    const hist = $('historyList');
    hist.textContent = '';
    const recent = state.history.slice(-15).reverse();
    if (!recent.length) {
      const li = document.createElement('li');
      li.textContent = 'Nothing yet.';
      hist.appendChild(li);
    }
    recent.forEach((h, i) => {
      const li = document.createElement('li');
      const span = document.createElement('span');
      span.textContent = h.label;
      li.appendChild(span);
      if (i === 0) li.appendChild(button('Undo', undo));
      hist.appendChild(li);
    });
  }

  function note(text, bad) {
    const el = $('lastLine');
    el.textContent = text;
    el.className = bad ? 'bad' : '';
  }

  function heard(text) {
    const el = $('lastLine');
    el.textContent = text;
    el.className = 'heard';
  }

  // ---------- sound ----------
  function say(text, always) {
    if (!('speechSynthesis' in window)) return;
    if (!always && !state.settings.speak) return;
    try {
      speechSynthesis.cancel();
      const u = new SpeechSynthesisUtterance(text);
      u.rate = 1.1;
      speechSynthesis.speak(u);
    } catch (e) { /* no voice available */ }
  }

  let audioCtx = null;
  function beep() {
    try {
      audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
      const osc = audioCtx.createOscillator();
      const gain = audioCtx.createGain();
      osc.frequency.value = 880;
      gain.gain.value = 0.15;
      osc.connect(gain).connect(audioCtx.destination);
      osc.start();
      osc.stop(audioCtx.currentTime + 0.12);
    } catch (e) { /* no audio */ }
  }

  // ---------- speech recognition ----------
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  let rec = null;
  let running = false;
  let wakeOn = false;
  let pttHeld = false;
  let directUntil = 0;   // results before this time are commands (button just released)
  let armedUntil = 0;    // results before this time are commands (wake word just heard)
  let startedAt = 0;
  let quickEnds = 0;
  let lastFinal = { text: '', at: 0 };
  let armTimer = null;

  function isDirect() {
    const now = Date.now();
    return pttHeld || now < directUntil || now < armedUntil;
  }

  function startRec() {
    if (!SR || running || !(wakeOn || pttHeld)) return;
    rec = new SR();
    rec.lang = navigator.language || 'en-US';
    rec.continuous = wakeOn;
    rec.interimResults = true;
    rec.maxAlternatives = 5;
    rec.onresult = onResult;
    rec.onerror = onError;
    rec.onend = onEnd;
    try {
      rec.start();
      running = true;
      startedAt = Date.now();
    } catch (e) {
      running = false;
    }
    showMic();
  }

  function stopRec(abort) {
    if (!rec || !running) return;
    try { abort ? rec.abort() : rec.stop(); } catch (e) { /* already stopped */ }
  }

  function onResult(e) {
    for (let i = e.resultIndex; i < e.results.length; i++) {
      const res = e.results[i];
      if (!res.isFinal) {
        if (isDirect()) heard(res[0].transcript);
        continue;
      }
      const alts = [];
      for (let k = 0; k < res.length; k++) {
        const t = res[k].transcript.trim();
        if (t && !alts.includes(t)) alts.push(t);
      }
      if (alts.length) onFinal(alts);
    }
  }

  function onFinal(alts) {
    const now = Date.now();
    // Some phones deliver the same final phrase twice.
    if (alts[0] === lastFinal.text && now - lastFinal.at < 2000) return;
    lastFinal = { text: alts[0], at: now };

    if (isDirect()) {
      armedUntil = 0;
      if (!pttHeld) directUntil = 0;
      runCommand(alts);
      showMic();
      return;
    }
    if (!wakeOn) return;

    // Not addressed to us unless the wake word is in it. Anything else is dropped unseen.
    const commands = [];
    let woke = false;
    for (const text of alts) {
      const rest = P.findWake(text, state.settings.wakeWord);
      if (rest === null) continue;
      woke = true;
      if (rest) commands.push(rest);
    }
    if (!woke) return;
    if (commands.length) {
      runCommand(commands);
    } else {
      armedUntil = now + ARM_MS;
      beep();
      clearTimeout(armTimer);
      armTimer = setTimeout(showMic, ARM_MS + 50);
    }
    showMic();
  }

  function onError(e) {
    if (e.error === 'not-allowed' || e.error === 'service-not-allowed') {
      wakeOn = false;
      pttHeld = false;
      note('Microphone is blocked. Allow it in the browser’s site settings.', true);
    } else if (e.error === 'audio-capture') {
      wakeOn = false;
      note('No microphone found.', true);
    } else if (e.error === 'network') {
      wakeOn = false;
      pttHeld = false;
      note(navigator.brave
        ? 'Brave blocks the speech service. Open this page in Chrome or Edge.'
        : 'Couldn’t reach the browser’s speech service. Check the connection, or try Chrome.', true);
    }
  }

  function onEnd() {
    running = false;
    quickEnds = Date.now() - startedAt < 1000 ? quickEnds + 1 : 0;
    if (quickEnds >= 5) {
      quickEnds = 0;
      if (wakeOn) {
        wakeOn = false;
        note('Wake word listening keeps stopping in this browser. Use Hold to talk.', true);
      }
      pttHeld = false;
    }
    if (wakeOn || pttHeld) setTimeout(startRec, 300);
    showMic();
  }

  function showMic() {
    const dot = $('dot');
    const live = isDirect();
    dot.className = live ? 'live' : (wakeOn ? 'wake' : '');
    $('micText').textContent = live
      ? 'Listening…'
      : wakeOn ? `Waiting for “${state.settings.wakeWord}”` : (SR ? 'Mic off' : 'Voice not supported in this browser');
    $('ptt').classList.toggle('held', pttHeld);
    $('ptt').textContent = pttHeld ? 'Listening…' : 'Hold to talk';
    $('wakeBtn').classList.toggle('on', wakeOn);
  }

  function pressTalk() {
    if (!SR || pttHeld) return;
    pttHeld = true;
    quickEnds = 0;
    try { speechSynthesis.cancel(); } catch (e) { /* no voice */ }
    startRec();
    showMic();
    keepAwake();
  }

  function releaseTalk() {
    if (!pttHeld) return;
    pttHeld = false;
    directUntil = Date.now() + RELEASE_MS;
    if (!wakeOn) stopRec(false);
    setTimeout(showMic, RELEASE_MS + 50);
    showMic();
  }

  function toggleWake() {
    if (!SR) return;
    wakeOn = !wakeOn;
    quickEnds = 0;
    armedUntil = 0;
    // The engine restarts itself from onEnd in the right mode.
    if (running) stopRec(true); else startRec();
    showMic();
    keepAwake();
  }

  // ---------- keep the screen on ----------
  let wakeLock = null;
  async function keepAwake() {
    if (!('wakeLock' in navigator) || wakeLock) return;
    try {
      wakeLock = await navigator.wakeLock.request('screen');
      wakeLock.addEventListener('release', () => { wakeLock = null; });
    } catch (e) { /* not allowed right now */ }
  }
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') {
      keepAwake();
      if (wakeOn) startRec();
    }
  });

  // ---------- wiring ----------
  const ptt = $('ptt');
  ptt.addEventListener('pointerdown', (e) => {
    e.preventDefault();
    try { ptt.setPointerCapture(e.pointerId); } catch (err) { /* older browsers */ }
    pressTalk();
  });
  ptt.addEventListener('pointerup', releaseTalk);
  ptt.addEventListener('pointercancel', releaseTalk);
  ptt.addEventListener('contextmenu', (e) => e.preventDefault());

  document.addEventListener('keydown', (e) => {
    if (e.code !== 'Space' || e.repeat) return;
    const tag = (e.target.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea' || $('menu').open) return;
    e.preventDefault();
    pressTalk();
  });
  document.addEventListener('keyup', (e) => { if (e.code === 'Space') releaseTalk(); });

  $('wakeBtn').addEventListener('click', toggleWake);
  $('undoBtn').addEventListener('click', undo);
  $('helpBtn').addEventListener('click', () => { renderMenu(); $('menu').showModal(); });
  $('closeBtn').addEventListener('click', () => $('menu').close());

  $('typeForm').addEventListener('submit', (e) => {
    e.preventDefault();
    const v = $('typeInput').value.trim();
    if (!v) return;
    if (runCommand([v]) !== false) $('typeInput').value = '';
    if (!$('pick').hidden) $('menu').close();
  });

  $('addForm').addEventListener('submit', (e) => {
    e.preventDefault();
    const v = $('addInput').value.trim();
    if (v) addPlayers([v]);
    $('addInput').value = '';
  });

  $('wakeInput').value = state.settings.wakeWord;
  $('wakeInput').addEventListener('change', () => {
    state.settings.wakeWord = $('wakeInput').value.trim() || 'scorekeeper';
    $('wakeInput').value = state.settings.wakeWord;
    save();
    showMic();
  });

  $('speakBox').checked = !!state.settings.speak;
  $('speakBox').addEventListener('change', () => {
    state.settings.speak = $('speakBox').checked;
    save();
  });

  $('resetBtn').addEventListener('click', resetScores);
  $('clearBtn').addEventListener('click', () => {
    if (!state.players.length) return;
    remember('Removed all players');
    state.players = [];
    done('Removed all players', 'Board cleared');
  });

  if (!SR) {
    $('ptt').disabled = true;
    $('wakeBtn').disabled = true;
    $('supportNote').textContent = 'This browser has no speech recognition. Use Chrome on Android or desktop, or Safari on iPhone. Tapping and typing still work.';
  } else if (navigator.brave) {
    $('supportNote').textContent = 'Brave blocks the speech service this app relies on, so voice won’t work here. Open the page in Chrome or Edge. Tapping and typing still work.';
    note('Voice doesn’t work in Brave. Open this page in Chrome or Edge.', true);
  } else if (!window.isSecureContext) {
    $('supportNote').textContent = 'The microphone only works when this page is served over HTTPS (or from localhost).';
  } else {
    $('supportNote').textContent = 'Speech is turned into text by the browser’s own service, so it needs an internet connection.';
  }

  render();
  showMic();
})();
