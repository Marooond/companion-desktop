/* Companion browser helper: the link to Companion on this PC.
 *
 * It connects to Companion's native-messaging host (which only accepts this extension) and does
 * what the core asks: list windows and tabs, open/switch/close tabs, go back or forward, and run
 * page.js in a tab when the core needs to read or scroll the page. It never sends anything
 * anywhere else, and it does nothing on its own. */
'use strict';

const HOST = 'com.companion.browser';
const MIN_RETRY = 2000;
const MAX_RETRY = 5 * 60 * 1000;

let port = null;
let retry = MIN_RETRY;
let timer = null;

function brand() {
  const brands = (navigator.userAgentData && navigator.userAgentData.brands || []).map((b) => b.brand);
  if (brands.some((b) => /Edge/i.test(b))) return 'edge';
  if (brands.some((b) => /Brave/i.test(b))) return 'brave';
  if (brands.some((b) => /Opera/i.test(b))) return 'opera';
  if (brands.some((b) => /Vivaldi/i.test(b))) return 'vivaldi';
  if (brands.some((b) => /Google Chrome/i.test(b))) return 'chrome';
  return 'chromium';
}

function send(msg) {
  if (port) {
    try { port.postMessage(msg); } catch (e) { /* the port just closed */ }
  }
}

function connect() {
  timer = null;
  if (port) return;
  try {
    port = chrome.runtime.connectNative(HOST);
  } catch (e) {
    port = null;
    schedule();
    return;
  }
  port.onMessage.addListener(onMessage);
  port.onDisconnect.addListener(() => {
    void chrome.runtime.lastError;      // "host not found" until Companion's helper is installed
    port = null;
    schedule();
  });
}

function schedule() {
  if (timer) return;
  timer = setTimeout(connect, retry);
  retry = Math.min(retry * 2, MAX_RETRY);
}

async function onMessage(msg) {
  if (!msg || typeof msg !== 'object') return;
  if (msg.event === 'core') {
    if (msg.up) {
      retry = MIN_RETRY;
      send({ event: 'hello', browser: brand(), version: chrome.runtime.getManifest().version });
    }
    return;
  }
  if (typeof msg.id !== 'number') return;
  try {
    const result = await handle(String(msg.op || ''), msg.args && typeof msg.args === 'object' ? msg.args : {});
    send({ id: msg.id, ok: true, result: result === undefined ? null : result });
  } catch (e) {
    send({ id: msg.id, ok: false, error: String(e && e.message || e).slice(0, 300) });
  }
}

// ------------------------------------------------------------------ requests
function tabInfo(t) {
  return { id: t.id, index: t.index, title: t.title || '', url: t.url || t.pendingUrl || '', active: !!t.active,
           pinned: !!t.pinned, audible: !!t.audible, status: t.status || '', discarded: !!t.discarded };
}

function webUrl(url) {
  const u = String(url || '');
  return /^https?:\/\//i.test(u) ? u : null;
}

function tabId(args) {
  const id = Number(args.tab);
  if (!Number.isInteger(id)) throw new Error('Which tab?');
  return id;
}

async function waitLoaded(id, timeoutMs) {
  const deadline = Date.now() + Math.min(Math.max(timeoutMs || 8000, 500), 20000);
  while (Date.now() < deadline) {
    const t = await chrome.tabs.get(id);
    if (t.status === 'complete') return tabInfo(t);
    await new Promise((r) => setTimeout(r, 150));
  }
  return tabInfo(await chrome.tabs.get(id));
}

function callPage(fn, args) {
  const p = globalThis.__companionPage;
  if (!p) return { __missing: true };
  return p.run(fn, args);
}

async function page(id, fn, args, allFrames) {
  const target = { tabId: id, allFrames: !!allFrames };
  let res = await chrome.scripting.executeScript({ target, func: callPage, args: [fn, args || {}] });
  if (res.some((r) => r && r.result && r.result.__missing)) {
    await chrome.scripting.executeScript({ target, files: ['page.js'] });
    res = await chrome.scripting.executeScript({ target, func: callPage, args: [fn, args || {}] });
  }
  return allFrames ? res.map((r) => r && r.result).filter(Boolean) : (res[0] && res[0].result);
}

async function handle(op, args) {
  switch (op) {
    case 'windows': {
      const wins = await chrome.windows.getAll({ populate: true });
      return wins.map((w) => ({ id: w.id, focused: !!w.focused, state: w.state, type: w.type, incognito: !!w.incognito,
                                left: w.left, top: w.top, width: w.width, height: w.height,
                                tabs: (w.tabs || []).map(tabInfo) }));
    }
    case 'open': {
      const url = webUrl(args.url);
      if (!url) throw new Error('Only web addresses (http or https) can be opened.');
      const opts = { url, active: args.active !== false };
      if (Number.isInteger(args.window)) opts.windowId = args.window;
      const t = await chrome.tabs.create(opts);
      return args.wait ? waitLoaded(t.id, args.timeout) : tabInfo(t);
    }
    case 'navigate': {
      const url = webUrl(args.url);
      if (!url) throw new Error('Only web addresses (http or https) can be opened.');
      const t = await chrome.tabs.update(tabId(args), { url });
      return args.wait ? waitLoaded(t.id, args.timeout) : tabInfo(t);
    }
    case 'activate': {
      const t = await chrome.tabs.update(tabId(args), { active: true });
      await chrome.windows.update(t.windowId, { focused: true });
      return tabInfo(t);
    }
    case 'close':
      await chrome.tabs.remove(tabId(args));
      return {};
    case 'restore': {
      const s = await chrome.sessions.restore();
      return s && s.tab ? tabInfo(s.tab) : {};
    }
    case 'back':
      await chrome.tabs.goBack(tabId(args));
      return args.wait ? waitLoaded(tabId(args), args.timeout) : {};
    case 'forward':
      await chrome.tabs.goForward(tabId(args));
      return args.wait ? waitLoaded(tabId(args), args.timeout) : {};
    case 'reload':
      await chrome.tabs.reload(tabId(args));
      return {};
    case 'wait':
      return waitLoaded(tabId(args), args.timeout);
    case 'page': {
      const fn = String(args.fn || '');
      if (!/^(elements|box|read|facts|cookies|scroll|find)$/.test(fn)) throw new Error('Unknown page request.');
      return page(tabId(args), fn, args.args, fn === 'cookies');
    }
    default:
      throw new Error('Unknown request ' + op);
  }
}

chrome.runtime.onStartup.addListener(connect);
chrome.runtime.onInstalled.addListener(connect);
connect();
