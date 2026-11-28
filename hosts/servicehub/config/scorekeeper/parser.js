// Scorekeeper command parser. Pure functions, no DOM: loaded by the page and by the node tests.
(function (root) {
  'use strict';

  const UNITS = {
    zero: 0, one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9,
    ten: 10, eleven: 11, twelve: 12, thirteen: 13, fourteen: 14, fifteen: 15, sixteen: 16,
    seventeen: 17, eighteen: 18, nineteen: 19,
  };
  const TENS = { twenty: 20, thirty: 30, forty: 40, fifty: 50, sixty: 60, seventy: 70, eighty: 80, ninety: 90 };
  const SCALES = { hundred: 100, thousand: 1000 };
  // Speech-to-text sometimes writes a spoken number as its sound-alike word.
  const HOMOPHONES = { to: 2, too: 2, for: 4, won: 1, ate: 8 };
  const CONNECTORS = new Set(['to', 'from', 'for', 'points', 'point']);

  const POS = new Set(['add', 'plus', 'give', 'gives', 'gets', 'get', 'got', 'award', 'awards',
    'scores', 'scored', 'earns', 'earned', 'gain', 'gains', 'increase']);
  const NEG = new Set(['subtract', 'minus', 'remove', 'deduct', 'lose', 'loses', 'lost', 'dock',
    'negative', 'less', 'decrease']);
  const TAKE = new Set(['take', 'takes']);
  const STOP = new Set(['to', 'from', 'for', 'points', 'point', 'score', 'scores', 'the', 'of', 'off',
    'away', 'please', 'a', 'an', 'and', 'by', 'with', 'his', 'her', 'their', 'player', 'total', 'set',
    'is', 'at', 'now', 'has', 'have', 'on', 'in', 'hey', 'ok', 'okay', 'uh', 'um']);

  const DIGITS = /^-?\d+(\.\d+)?$/;

  function normalize(text) {
    return String(text || '')
      .toLowerCase()
      .replace(/[‘’]/g, "'")
      .replace(/(\d),(?=\d{3}\b)/g, '$1')
      .replace(/\+/g, ' plus ')
      .replace(/(\p{L})-(?=\p{L})/gu, '$1 ')
      .replace(/-(?!\d)/g, ' ')
      .replace(/\.(?!\d)/g, ' ')
      .replace(/[^\p{L}\p{N}.' -]/gu, ' ')
      .replace(/\s+/g, ' ')
      .trim();
  }

  function stripPossessive(s) {
    return s.replace(/'s\b/g, '').replace(/'/g, '');
  }

  function isNumberWord(t) {
    return t in UNITS || t in TENS || t in SCALES;
  }

  // Finds the first number in a token list. Returns { value, start, end } or null.
  function extractNumber(tokens) {
    for (let i = 0; i < tokens.length; i++) {
      const t = tokens[i];
      if (DIGITS.test(t)) {
        let value = parseFloat(t);
        let end = i + 1;
        if (tokens[end] in SCALES) { value *= SCALES[tokens[end]]; end++; }
        return { value, start: i, end };
      }
      const article = (t === 'a' || t === 'an') && tokens[i + 1] in SCALES;
      if (isNumberWord(t) || article) {
        let j = article ? i + 1 : i;
        let total = 0;
        let cur = 0;
        for (; j < tokens.length; j++) {
          const w = tokens[j];
          if (w in UNITS) cur += UNITS[w];
          else if (w in TENS) cur += TENS[w];
          else if (w === 'hundred') cur = (cur || 1) * 100;
          else if (w === 'thousand') { total += (cur || 1) * 1000; cur = 0; }
          else if (w === 'and' && isNumberWord(tokens[j + 1] || '')) continue;
          else break;
        }
        return { value: total + cur, start: i, end: j };
      }
    }
    for (let i = 0; i < tokens.length - 1; i++) {
      if (tokens[i] in HOMOPHONES && CONNECTORS.has(tokens[i + 1])) {
        return { value: HOMOPHONES[tokens[i]], start: i, end: i + 1 };
      }
    }
    return null;
  }

  function levenshtein(a, b) {
    if (a === b) return 0;
    const prev = [];
    for (let j = 0; j <= b.length; j++) prev[j] = j;
    for (let i = 1; i <= a.length; i++) {
      let last = prev[0];
      prev[0] = i;
      for (let j = 1; j <= b.length; j++) {
        const tmp = prev[j];
        prev[j] = Math.min(prev[j] + 1, prev[j - 1] + 1, last + (a[i - 1] === b[j - 1] ? 0 : 1));
        last = tmp;
      }
    }
    return prev[b.length];
  }

  function soundex(s) {
    const codes = { b: 1, f: 1, p: 1, v: 1, c: 2, g: 2, j: 2, k: 2, q: 2, s: 2, x: 2, z: 2, d: 3, t: 3, l: 4, m: 5, n: 5, r: 6 };
    const letters = s.replace(/[^a-z]/g, '');
    if (!letters) return '';
    let out = letters[0];
    let prev = codes[letters[0]] || 0;
    for (let i = 1; i < letters.length && out.length < 4; i++) {
      const ch = letters[i];
      const code = codes[ch] || 0;
      if (code && code !== prev) out += code;
      if (ch !== 'h' && ch !== 'w') prev = code;
    }
    return (out + '000').slice(0, 4);
  }

  function nameKey(name) {
    return stripPossessive(normalize(name));
  }

  // How well a heard fragment matches a player name: 0 = no match, higher = better.
  function matchTier(cand, name) {
    if (!cand || !name) return 0;
    if (cand === name) return 4;
    if (cand === name + 's') return 3;
    const dist = levenshtein(cand, name);
    const longest = Math.max(cand.length, name.length);
    if (longest >= 3 && dist <= 1) return 2;
    if (cand[0] === name[0] && soundex(cand) === soundex(name)) return 2;
    if (dist / longest <= 0.34) return 1;
    if (cand.length >= 3 && (name.startsWith(cand) || cand.startsWith(name)) && name.length >= 3) return 1;
    return 0;
  }

  // Fuzzy lookup. Returns the player, or null when nobody (or more than one person) fits.
  function resolvePlayer(candTokens, players) {
    const cands = new Set();
    if (candTokens.length) cands.add(candTokens.join(' '));
    for (let i = 0; i < candTokens.length; i++) {
      cands.add(candTokens[i]);
      if (i + 1 < candTokens.length) cands.add(candTokens[i] + ' ' + candTokens[i + 1]);
    }
    let best = 0;
    let winners = [];
    for (const p of players) {
      const key = nameKey(p.name);
      let tier = 0;
      for (const c of cands) tier = Math.max(tier, matchTier(c, key));
      if (tier > best) { best = tier; winners = [p]; }
      else if (tier === best && tier > 0) winners.push(p);
    }
    return winners.length === 1 ? winners[0] : null;
  }

  // Exact lookup: the longest player name that appears as whole words. Returns { player, start, end } or null.
  function findExactPlayer(tokens, players) {
    const sorted = players.slice().sort((a, b) => nameKey(b.name).length - nameKey(a.name).length);
    for (const p of sorted) {
      const nameTokens = nameKey(p.name).split(' ').filter(Boolean);
      if (!nameTokens.length) continue;
      for (let i = 0; i + nameTokens.length <= tokens.length; i++) {
        let ok = true;
        for (let k = 0; k < nameTokens.length; k++) {
          if (tokens[i + k] !== nameTokens[k]) { ok = false; break; }
        }
        if (ok) return { player: p, start: i, end: i + nameTokens.length };
      }
    }
    return null;
  }

  function titleCase(s) {
    return s.replace(/(^|\s)(\p{L})/gu, (m, sp, ch) => sp + ch.toUpperCase());
  }

  // Turns a heard phrase into an action. Returns null when it is not a command.
  function parse(text, players) {
    players = players || [];
    const n = normalize(text);
    if (!n) return null;

    if (/\b(undo|scratch that|take that back)\b/.test(n)) return { type: 'undo' };

    let m = n.match(/\b(?:add|new)(?: a| an)?(?: new)? players? (?:named |called )?(.+)$/);
    if (m) {
      const names = m[1].split(/\s+and\s+/).map((s) => titleCase(s.trim())).filter(Boolean);
      if (names.length) return { type: 'addPlayers', names };
    }

    const plain = stripPossessive(n);

    m = plain.match(/\b(?:remove|delete|drop) player (.+)$/);
    if (m) {
      const tokens = m[1].split(' ');
      const exact = findExactPlayer(tokens, players);
      const player = exact ? exact.player : resolvePlayer(tokens, players);
      return player ? { type: 'removePlayer', player } : { type: 'unknownPlayer', mode: 'remove', amount: 0, heard: m[1] };
    }

    if (/\b(reset|clear)\b.*\bscores?\b/.test(n) || /\b(new game|start over)\b/.test(n)) return { type: 'reset' };

    if (/\b(read|what's|whats|what is|what are|tell me|say|check)\b.*\bscores?\b/.test(n) ||
        /\bscore check\b/.test(n) || /\bwho(?:'s| is)? (?:winning|ahead|in the lead)\b/.test(n)) {
      const exact = findExactPlayer(plain.split(' '), players);
      return exact ? { type: 'read', player: exact.player } : { type: 'read' };
    }

    // Score change: needs an amount and a player, in any order.
    let tokens = plain.split(' ').filter(Boolean);
    const isSet = tokens.includes('set');
    const takeAway = tokens.some((t) => TAKE.has(t)) && tokens.some((t) => t === 'from' || t === 'away' || t === 'off');
    const negWord = tokens.some((t) => NEG.has(t)) || takeAway;
    const hasVerb = isSet || negWord || tokens.some((t) => POS.has(t) || TAKE.has(t));

    const exact = findExactPlayer(tokens, players);
    if (exact) tokens = tokens.slice(0, exact.start).concat(tokens.slice(exact.end));

    const num = extractNumber(tokens);
    if (!num) return null;
    if (!hasVerb && !exact) return null;

    const negative = negWord || num.value < 0;
    const amount = (negative ? -1 : 1) * Math.abs(num.value);
    const mode = isSet ? 'set' : 'add';

    if (exact) return { type: 'change', mode, amount, player: exact.player };

    const rest = tokens.slice(0, num.start).concat(tokens.slice(num.end))
      .filter((t) => !STOP.has(t) && !POS.has(t) && !NEG.has(t) && !TAKE.has(t) && !DIGITS.test(t));
    const player = resolvePlayer(rest, players);
    if (player) return { type: 'change', mode, amount, player };
    return { type: 'unknownPlayer', mode, amount, heard: rest.join(' ') };
  }

  // Looks for the wake word. Returns the words after it ('' if it ended the phrase), or null if absent.
  function findWake(text, wakeWord) {
    const target = normalize(wakeWord).replace(/[^\p{L}\p{N}]/gu, '');
    if (!target) return null;
    const tokens = normalize(text).split(' ').filter(Boolean);
    for (let i = 0; i < tokens.length; i++) {
      for (let len = 1; len <= 4 && i + len <= tokens.length; len++) {
        const joined = tokens.slice(i, i + len).join('').replace(/[^\p{L}\p{N}]/gu, '');
        if (joined === target || (target.length >= 6 && levenshtein(joined, target) <= 1)) {
          return tokens.slice(i + len).join(' ');
        }
      }
    }
    return null;
  }

  const api = { parse, findWake, normalize, extractNumber, resolvePlayer, titleCase, nameKey };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.ScoreParser = api;
})(typeof self !== 'undefined' ? self : this);
