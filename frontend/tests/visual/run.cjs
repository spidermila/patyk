// Visual gate: serves frontend/dist (trimmed bootstrap) in headless chromium, in the dark and the light theme
// (colorScheme drives the inline theme script): ACL page at 1280px/375px (computed contrast, geometry),
// Candidates at 375px (computed fonts), every route at 375/1280 (structure, computed contrast sweep of all
// text and UI boundaries, focus rings), no theme flash, theme toggle persistence.
// Screenshots go to tests/visual/out (git-ignored). Run: npm run test:visual
// Needs playwright-core + a chromium: set PLAYWRIGHT_CORE (module dir) and/or PLAYWRIGHT_BROWSERS_PATH,
// otherwise ~/.npm/_npx/*/node_modules/playwright-core is searched. Exits non-zero if unavailable.
// Also needs axe-core (AXE_CORE = its module dir, else ./node_modules, else ~/.npm/_npx/*/node_modules/axe-core). Not in package.json:
// fetch it once with `npx --yes -p axe-core@4 node -e 0`. axe runs on every route and on the open dialogs, drawer and phone menu.
// The build budgets (CSS, entry JS, initial transfer at /, images) are checked from dist and from what chromium loads at /.
const http = require('http'), fs = require('fs'), path = require('path'), os = require('os'), zlib = require('zlib');
const fail = msg => { console.error(`test:visual cannot run: ${msg}`); process.exit(2); };
function loadPlaywright() {
  const dirs = [process.env.PLAYWRIGHT_CORE, 'playwright-core'];
  const npx = path.join(os.homedir(), '.npm', '_npx');
  if (fs.existsSync(npx)) for (const d of fs.readdirSync(npx)) dirs.push(path.join(npx, d, 'node_modules', 'playwright-core'));
  for (const d of dirs.filter(Boolean)) { try { return require(d).chromium; } catch { /* try next */ } }
  return fail('playwright-core not found (set PLAYWRIGHT_CORE to its directory)');
}
function loadAxe() {
  const dirs = [process.env.AXE_CORE, path.join(__dirname, '..', '..', 'node_modules', 'axe-core')];
  const npx = path.join(os.homedir(), '.npm', '_npx');
  if (fs.existsSync(npx)) for (const d of fs.readdirSync(npx)) dirs.push(path.join(npx, d, 'node_modules', 'axe-core'));
  for (const d of dirs.filter(Boolean)) { try { return fs.readFileSync(path.join(d, 'axe.min.js'), 'utf8'); } catch { /* try next */ } }
  return fail('axe-core not found (set AXE_CORE to its directory, or run `npx --yes -p axe-core@4 node -e 0` once)');
}
const DIST = process.env.DIST || path.join(__dirname, '..', '..', 'dist');
const OUT = process.env.OUT || path.join(__dirname, 'out');
fs.mkdirSync(OUT, { recursive: true });
if (!fs.existsSync(path.join(DIST, 'index.html'))) fail(`${DIST} has no build`);
const chromium = loadPlaywright();
const AXE = loadAxe();
const MIN = 4.5;
const R = (id, comment, mac, interface_, action, disabled = false) => ({ id, comment, mac, interface: interface_, action, disabled });
const RULES = [
  R('r0', 'phone', '02:00:00:00:00:01', 'private', 'accept'),
  R('r1', 'tv', '02:00:00:00:00:02', 'guests', 'accept'),
  R('r2', 'block guests', '', 'guests', 'reject'),
  R('r3', 'laptop behind the wall', '02:00:00:00:00:03', 'guests', 'accept'),
  R('r4', 'any interface', '02:00:00:00:00:04', '', 'accept'),
  R('r5', 'old iot rule', '02:00:00:00:00:05', 'IOT', 'reject', true),
  R('r6', 'allow iot', '', 'IOT', 'accept'),
  R('r7', 'private default', '', 'private', 'reject'),
  R('r9', 'late iot rule', '02:00:00:00:00:07', 'IOT', 'reject'),
  R('r8', 'late private rule', '02:00:00:00:00:06', 'private', 'accept'),
];
const MASTER = {
  initialised: true, rules: RULES, devices: ['ccr', 'ax3'],
  status: Object.fromEntries(RULES.map((r, i) => [r.id, {
    ccr: { state: 'in_sync', last_used: i % 2 ? '2026-10-18 10:31:45' : null, last_used_kind: i % 2 ? 'rejected' : null, last_used_since: '2026-10-18 09:00:00' },
    ax3: { state: 'in_sync', last_used: i % 2 ? null : '2026-10-18 11:13:45', last_used_kind: i % 2 ? null : 'allowed', last_used_since: '2026-10-18 09:00:00' },
  }])),
  extra: { ccr: [{ device: 'ccr', id: '*9', comment: 'stray', mac: '02:00:00:00:00:09', interface: 'guests', action: 'accept', disabled: false }], ax3: [] }, order_drift: { ccr: false, ax3: false }, errors: {},
};
// one agreeing and one disagreeing twin, for the look of their badges
MASTER.status.r3.ax3 = { state: 'twin', of: 'r1', disagrees: false, router_disabled: false };
MASTER.status.r9.ax3 = { state: 'twin', of: 'r5', disagrees: true, router_disabled: true };
// Candidates as the backend sends them (insights fields from tests/test_api_insights shapes, names shaped like the router samples)
const NET = (vlan_id, label, ssid = null) => ({ vlan_id, label, ssid });
const OLD_CAND = { interface: 'guests', timestamp: '2026-10-16 10:00:00', comment: '' };
const CANDS = [
  { // a: rich, with long vendor and hostname
    mac: '3C:22:FB:12:34:56', interface: '2.4GHz-hub-Sauna-1-2', detail: 'rejected', timestamp: '2026-10-17 10:02:00', device: 'ccr', comment: '',
    network: NET(190, 'IOT', 'net-iot'),
    lease: { ip: '203.0.113.225', hostname: 'Alice--iPad-One-with-a-very-long-hostname', server: 'iot-dhcp', status: 'bound', kind: 'static', class_id: null, comment: 'ipad-alice.lan', seen: '2026-10-17 09:58:00', device: 'ccr', network: NET(190, 'IOT') },
    lease_state: 'found',
    history: { seen_before: true, first_seen: '2025-10-02 08:00:00', last_seen: '2026-10-11 21:30:00', last_device: 'ccr', last_ap: '2.4GHz-hub-Sauna-1-2', last_ssid: 'net-iot', last_signal: -61, last_network: NET(190, 'IOT'), sessions: 14, past_lease: null, decisions: [{ time: '2026-09-04T10:00:00+01:00', summary: 'reject 3C:22:FB:12:34:56' }], last_decision: { action: 'reject', time: '2026-09-04T10:00:00+01:00' } },
    device_info: { vendor: 'Hon Hai Precision Industry Co., Ltd. Taiwan', randomized: false, hostname: 'Alice--iPad-One-with-a-very-long-hostname', class_id: null, others_with_hostname: ['AA:BB:CC:00:00:01', 'AA:BB:CC:00:00:02'], guess: 'Apple iPad' },
  },
  { // b: private MAC, never seen, no lease
    mac: 'DA:A1:19:00:00:01', interface: 'wifi141-2g', detail: 'rejected', timestamp: '2026-10-17 10:05:00', device: 'ax3', comment: '',
    network: NET(141, 'guests', 'net-guest'), lease: null, lease_state: 'none',
    history: { seen_before: false, first_seen: null, last_seen: null, last_device: null, last_ap: null, last_ssid: null, last_signal: null, last_network: null, sessions: 0, past_lease: null, decisions: [], last_decision: null },
    device_info: { vendor: null, randomized: true, hostname: null, class_id: null, others_with_hostname: [], guess: 'phone, tablet or laptop using a private MAC' },
  },
  { // c: stale dynamic lease still waiting, VLAN without a comment, allowed before
    mac: '00:1B:63:00:00:07', interface: 'wifi131-5g', detail: 'rejected', timestamp: '2026-10-17 10:07:00', device: 'ax3', comment: '',
    network: NET(131, null), lease: { ip: null, hostname: 'DESKTOP-AB12CDE', server: 'private-dhcp', status: 'waiting', kind: 'dynamic', class_id: 'MSFT 5.0', comment: '', seen: '2026-09-21 18:00:00', device: 'ccr', network: NET(131, null) },
    lease_state: 'found',
    history: { seen_before: true, first_seen: '2026-09-21 18:00:00', last_seen: '2026-09-21 18:00:00', last_device: 'ccr', last_ap: 'wifi131-5g', last_ssid: 'net-5g', last_signal: -70, last_network: null, sessions: 1, past_lease: null, decisions: [], last_decision: { action: 'accept', time: '2026-09-21T18:05:00+01:00' } },
    device_info: { vendor: 'Apple, Inc.', randomized: false, hostname: 'DESKTOP-AB12CDE', class_id: 'MSFT 5.0', others_with_hostname: ['AA:BB:CC:00:00:03'], guess: 'Windows PC' },
  },
  { // d: lease-only sighting (never on wifi): last_seen null, past lease, network unresolved, no vendor
    mac: '00:0C:29:00:00:09', interface: 'wifi190-2g', detail: 'rejected', timestamp: '2026-10-17 10:09:00', device: 'ax3', comment: '',
    network: null, lease: null, lease_state: 'none',
    history: { seen_before: true, first_seen: '2026-10-02 12:00:00', last_seen: null, last_device: null, last_ap: null, last_ssid: null, last_signal: null, last_network: null, sessions: 0, past_lease: { ip: '198.51.100.140', hostname: 'saffron', server: 'private-dhcp', class_id: null, seen: '2026-10-02 12:00:00', network: NET(131, 'private') }, decisions: [], last_decision: null },
    device_info: { vendor: null, randomized: false, hostname: 'saffron', class_id: null, others_with_hostname: [], guess: null },
  },
  { // e: every source failed on the server
    mac: '00:0C:29:00:00:0A', interface: 'wifi190-2g', detail: 'rejected', timestamp: '2026-10-17 10:10:00', device: 'ax3', comment: '',
    network: null, lease: null, lease_state: 'unknown', history: null,
    device_info: { vendor: null, randomized: false, hostname: null, class_id: null, others_with_hostname: [], guess: null },
  },
  { mac: '02:00:00:00:00:01', ...OLD_CAND }, // old payload shape: no insights keys at all
  { mac: '02:00:00:00:00:02', ...OLD_CAND, interface: 'IOT', timestamp: '2026-10-16 10:05:00', comment: 'tv' },
];
const RULE = { device: 'ccr', id: '*1', comment: 'phone', mac: '02:00:00:00:00:01', interface: 'guests', action: 'accept', disabled: false };
const CONFIG = { global: { log_dir: '/var/log', username: 'admin', port: 8080 }, devices: [{ name: 'ccr', address: '192.0.2.1', port: null, username: null, type: 'capsman' }, { name: 'ax3', address: '192.0.2.2', port: 2222, username: 'patyk', type: 'wifi' }] };
const PREVIEW = {
  rules: [{ mac: '02:00:00:00:00:01', interface: 'guests', action: 'accept', comment: 'phone', disabled: false, sources: ['ccr', 'ax3'] }],
  conflicts: [{ key: '02:00:00:00:00:01|guests|accept', field: 'comment', values: { ccr: 'phone', ax3: 'mobile' }, default: 'phone' }],
  contradictions: [{ mac: '02:00:00:00:00:02', interface: '', devices: ['ccr', 'ax3'] }], duplicates: [{ device: 'ccr', key: 'dup', ids: ['*1', '*2'] }],
};
const FINDINGS = {
  findings: [
    { id: 'f1', type: 'missing_on_device', device: 'ax3', rule: RULES[0], description: 'ax3: phone is not on the router', options: [{ id: 'add_to_device', label: 'Add it to the router' }, { id: 'remove_from_master', label: 'Remove it from the master list' }], default: 'add_to_device' },
    { id: 'f2', type: 'extra_on_device', device: 'ccr', rule: { id: '*9' }, description: 'ccr: stray is not in the master list', options: [{ id: 'adopt', label: 'Adopt it' }, { id: 'delete_from_device', label: 'Delete it from the router' }], default: null },
  ], safe: 1,
};
const HISTORY = [{ id: 'id1', time: '2026-10-16T10:00:00+01:00', trigger: { action: 'disable_rule', summary: 'disable r1 *1' }, counts: { ccr: 2, ax3: null }, master: 3 }];
const CHANGE = { mac: '02:00:00:00:00:01', interface: 'guests', old: { verdict: 'reject', rule: RULES[2] }, new: { verdict: 'accept', rule: RULES[0] } };
const SYNC = { state: 's1', master_changes: ['master order changes'], verdict_changes: [CHANGE], devices: [{ device: 'ccr', ops: [{ cmd: '/a move *2' }], verdict_changes: [CHANGE] }, { device: 'ax3', error: 'router error' }] };
const DETAILS = {
  mac: '02:00:00:00:00:01', focus: 'r0',
  rules: [{ rule: RULES[0], number: 1, status: { ccr: { state: 'in_sync', last_used: '2026-10-18 10:31:45', last_used_kind: 'rejected', last_used_since: '2026-10-18 09:00:00' }, ax3: { state: 'differs', fields: ['comment'], last_used: null, last_used_kind: null, last_used_since: '2026-10-18 09:00:00' } }, origin: { created_at: '2026-10-02 10:00:00', kind: 'manual', device: null, interface: null, rejected_at: null, sources: null, approx: false } }],
  device_rules: [{ device: 'ccr', id: '*1', number: 2, mac: '02:00:00:00:00:01', interface: 'guests', action: 'accept', comment: 'phone', disabled: false, in_master: true }],
  sighting: { first_seen: '2026-09-02 08:00:00', last_seen: '2026-10-15 11:45:00', device: 'ccr', ap: 'ap-1', ssid: 'net-iot', signal: -58, ip: '192.0.2.15', hostname: 'host-a', lease_status: 'bound', lease_seen: '2026-10-15 11:00:00' },
  insights: {
    network: NET(190, 'IOT', 'net-iot'),
    lease: CANDS[0].lease, lease_state: 'found', history: CANDS[0].history, device_info: CANDS[0].device_info,
  },
  connected: [], sessions: [], findings: [FINDINGS.findings[0]], snapshots: [{ id: 's1', time: '2026-10-14T10:00:00+01:00', summary: 'add master rule x' }], candidate: null,
  poll: { enabled: true, interval: 900, running: false, served: 1, time: '2026-10-15 12:00:00', next: '2026-10-15 12:15:00', devices: { ccr: 'ok' } },
};
DETAILS.rules[0].status.ax2 = { ...MASTER.status.r9.ax3, other: { number: 5, rule: RULES[5] } };
// /api/networks: a router that is new with a proposal of each kind, a stale member, a VLAN without a list, a router that was not read
const MEMBER = (device, list, over = {}) => ({ device, list, state: 'ok', vlan_ids: [141], ssids: ['mynet-obstacle'], interfaces: ['wifi141-2g', 'wifi141-5g'], label: 'Guest', ...over });
const LIST = (list, over = {}) => ({ list, vlan_ids: [], ssids: [], interfaces: [], label: null, network: null, mapped: false, ...over });
const PROPOSAL = (device, list, reason, network, over = {}) => ({ device, list, vlan_ids: [141], ssids: ['mynet-obstacle'], label: null, reason, network, candidates: [], ...over });
const NETWORKS = {
  networks: [
    { id: 1, token: '@1', name: 'Guests', rules: 2, members: [MEMBER('ccr', 'guests', { vlan_ids: [], ssids: [], interfaces: [] }), MEMBER('ax3', 'haven', { state: 'stale' })], missing_on: ['ax2'] },
    { id: 2, token: '@2', name: 'IoT with a rather long name to wrap on phones', rules: 0, members: [MEMBER('ccr', 'IOT', { vlan_ids: [190], ssids: ['mynet-iot'], label: 'IOT' })], missing_on: [] },
  ],
  devices: [
    { name: 'ccr', state: 'ok', lists: [LIST('guests', { network: 1, mapped: true }), LIST('IOT', { vlan_ids: [190], ssids: ['mynet-iot'], interfaces: ['a', 'b'], network: 2, mapped: true }), LIST('LAN', { mapped: 'ignored' })], unlisted: [{ vlan_id: 141, ssids: ['mynet-obstacle'] }] },
    { name: 'ax2', state: 'new', lists: [LIST('private', { vlan_ids: [131], ssids: ['mynet2g'] }), LIST('cams', { vlan_ids: [300], ssids: ['cam'] }), LIST('haven', { vlan_ids: [141], ssids: ['mynet-obstacle'] })], unlisted: [] },
    { name: 'ax3', state: 'unknown', lists: [], unlisted: [], read_failed: true },
  ],
  proposals: [
    PROPOSAL('ax2', 'private', 'new', { new: 'private' }, { vlan_ids: [131], ssids: ['mynet2g'] }),
    PROPOSAL('ax2', 'cams', 'same_vlan', 2, { vlan_ids: [300], ssids: ['cam'] }),
    PROPOSAL('ax2', 'haven', 'ambiguous', null, { candidates: [{ network: 1, reason: 'same_vlan' }, { network: 2, reason: 'same_ssid' }] }),
  ],
  pending: 3,
  links: [{ rule: 'r1', interface: 'guests', network: 1 }],
  unknown_tokens: ['@7'],
};
// API fixture by URL path (query stripped); the history list needs the total in a header
function fixture(url) {
  const u = url.split('?')[0].replace(/^https?:\/\/[^/]+/, '');
  if (u === '/api/master') return { json: MASTER };
  if (u === '/api/candidates') return { json: CANDS };
  if (u === '/api/acl') return { json: [RULE] };
  if (u === '/api/acl/interfaces') return { json: ['guests', 'IOT', 'wifi131-2g'] };
  if (u.startsWith('/api/acl/rule/')) return { json: RULE };
  if (u === '/api/configuration') return { json: CONFIG };
  if (u === '/api/history') return { json: HISTORY, headers: { 'x-total-count': '1' } };
  if (u === '/api/history/id1') return { json: { id: 'id1', time: HISTORY[0].time, trigger: HISTORY[0].trigger, devices: { ccr: [RULE], ax3: null }, master: MASTER, diff: null } };
  if (u === '/api/history/id1/diff') return { json: { devices: [{ device: 'ccr', added: [RULE], removed: [RULES[1]], changed: [{ rule: RULES[0], fields: { action: { old: 'reject', new: 'accept' } } }], order_changed: true }, { device: 'ax3', error: 'unreachable' }], master: { added: [], removed: [], changed: [], order_changed: false } } };
  if (u === '/api/networks') return { json: NETWORKS };
  if (u === '/api/networks/link') return { json: { ...SYNC, master_changes: ['guests -> network Guests'] } };
  if (u === '/api/master/sync') return { json: SYNC };
  if (u === '/api/history/id1/rollback') return { json: { ...SYNC, warnings: [] } };
  if (u === '/api/poll/status') return { json: DETAILS.poll };
  if (u.endsWith('/details')) return { json: DETAILS };
  if (u === '/api/master/import/preview') return { json: PREVIEW };
  if (u === '/api/master/inconsistencies') return { json: FINDINGS };
  return { json: {} };
}
const SNAP_SELECTORS = ['table', '.table-responsive', 'th', 'td', '.mac-address', '.clickable', 'button', 'a.btn', 'h1', '.alert', 'input', '.grip', '.form-control', '.badge'];
const PAGES = ['/', '/candidates', '/ACL', '/acl/raw', '/acl/master/new', '/acl/master/r0', '/acl/import', '/edit/ccr/*1', '/history', '/configuration', '/networks'];
const gz = f => zlib.gzipSync(fs.readFileSync(f)).length;
const lum = ([r, g, b]) => { const f = c => { c /= 255; return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; }; return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };


// Installed into every page: computed backgrounds (colour, hatch, inset shadow layers) and contrast.
function pageLib() {
  // rgb()/rgba() in 0-255, or color(srgb ...) in 0-1 (what color-mix() computes to)
  const parse = c => { const m = c.match(/[\d.]+/g).map(Number), k = c.startsWith('color(') ? 255 : 1; return { r: m[0] * k, g: m[1] * k, b: m[2] * k, a: m.length > 3 ? m[3] : 1 }; };
  const lum = ({ r, g, b }) => { const f = c => { c /= 255; return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; }; return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
  const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
  const over = (top, base) => ({ r: top.r * top.a + base.r * (1 - top.a), g: top.g * top.a + base.g * (1 - top.a), b: top.b * top.a + base.b * (1 - top.a), a: 1 });
  // Opaque colour behind the content of `el`: walks up to the first opaque background, then paints the layers
  // back down. A hatch is blended at full strength (withHatch; text is judged with and without it) and an inset box-shadow (striped rows) is applied.
  function bgOf(el, withHatch = true) {
    const chain = [];
    for (let n = el; n; n = n.parentElement) {
      const cs = getComputedStyle(n), c = parse(cs.backgroundColor);
      const sh = cs.boxShadow.match(/((?:rgba?|color)\([^)]*\))[^,]*inset/); // color(srgb ...) is what color-mix() computes to
      chain.push({ c, hatch: cs.backgroundImage.includes('repeating-linear-gradient'), shadow: sh ? parse(sh[1]) : null });
      if (c.a === 1) break;
    }
    // the custom property serialises as #rrggbbaa; a probe element turns it into rgba()
    const probe = document.body.appendChild(document.createElement('i'));
    probe.style.color = 'var(--acl-hatch)';
    const hatch = parse(getComputedStyle(probe).color);
    probe.remove();
    let base = chain[chain.length - 1].c.a === 1 ? chain[chain.length - 1].c : { r: 255, g: 255, b: 255, a: 1 };
    for (let i = chain.length - 1; i >= 0; i--) {
      const l = chain[i];
      if (i < chain.length - 1 || l.c.a !== 1) base = over(l.c, base);
      if (l.hatch && withHatch) base = over(hatch, base);
      if (l.shadow) base = over(l.shadow, base);
    }
    return base;
  }
  const desc = el => `${el.tagName.toLowerCase()}${el.className && typeof el.className === 'string' ? '.' + el.className.trim().split(/\s+/).join('.') : ''} "${(el.textContent || el.value || '').trim().slice(0, 24)}"`;
  const shown = el => { const r = el.getBoundingClientRect(), cs = getComputedStyle(el); return r.width > 1 && r.height > 1 && cs.visibility === 'visible' && cs.display !== 'none'; };
  const opacityOf = el => { let o = 1; for (let n = el; n; n = n.parentElement) o *= parseFloat(getComputedStyle(n).opacity); return o; };
  window.__g = { parse, lum, ratio, over, bgOf, desc, shown, opacityOf };
}

// Runs in the page: every text and UI pair on the page. Returns { texts, uis, min, fails[] }.
function sweepPage() {
  const g = window.__g, fails = [];
  let texts = 0, uis = 0, min = 99;
  const text = (el, why, pseudo = null) => {
    const cs = getComputedStyle(el, pseudo), px = parseFloat(cs.fontSize), large = px >= 24 || (px >= 18.66 && parseInt(cs.fontWeight, 10) >= 700);
    const need = large ? 3 : 4.5;
    for (const withHatch of [true, false]) {
      const bg = g.bgOf(el, withHatch), fg = g.over(g.parse(cs.color), bg), c = g.ratio(fg, bg);
      texts++; min = Math.min(min, c / need * 4.5);
      if (!(c >= need) || g.opacityOf(el) < 1) fails.push(`${why} ${g.desc(el)}${pseudo || ''}: ${c.toFixed(2)}:1 < ${need} (fg ${cs.color}, opacity ${g.opacityOf(el)}, hatch ${withHatch})`);
    }
  };
  const ui = (el, color, behind, label, need = 3) => {
    const c = g.ratio(g.over(g.parse(color), behind), behind);
    uis++;
    if (!(c >= need)) fails.push(`${label} ${g.desc(el)}: ${c.toFixed(2)}:1 < ${need} (${color})`);
  };
  for (const el of document.querySelectorAll('main *, header *')) {
    for (const pseudo of ['::before', '::after']) {
      const content = getComputedStyle(el, pseudo).content;
      if (content !== 'none' && content !== 'normal' && content !== '""' && g.shown(el)) text(el, 'pseudo text', pseudo);
    }
  }
  for (const el of document.querySelectorAll('[placeholder]')) if (g.shown(el) && !el.disabled) text(el, 'placeholder', '::placeholder');
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const seen = new Set();
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const el = n.parentElement;
    if (!n.textContent.trim() || seen.has(el) || /^(SCRIPT|STYLE|OPTION|TITLE)$/.test(el.tagName) || el.closest('select') || !g.shown(el) || el.closest(':disabled')) continue;
    seen.add(el); text(el, 'text');
  }
  for (const el of document.querySelectorAll('input:not([type=checkbox]):not([type=radio]), select, textarea')) {
    if (!g.shown(el) || el.disabled) continue;
    text(el, 'field text');
    ui(el, getComputedStyle(el).borderTopColor, g.bgOf(el.parentElement), 'field border');
  }
  for (const el of document.querySelectorAll('.btn-outline-secondary:not(:disabled), .theme-toggle, .shell-menu-button')) {
    if (g.shown(el)) ui(el, getComputedStyle(el).borderTopColor, g.bgOf(el.parentElement), 'button border');
  }
  for (const el of document.querySelectorAll('header a[aria-current=page]')) ui(el, getComputedStyle(el).borderBottomColor, g.bgOf(el.parentElement), 'current nav bar');
  for (const el of document.querySelectorAll('.alert')) ui(el, getComputedStyle(el).borderTopColor, g.bgOf(el), 'alert border');
  for (const el of document.querySelectorAll('.catchall-row > td')) ui(el, getComputedStyle(el).borderTopColor, g.bgOf(el.closest('tbody')), 'catch-all border');
  for (const el of document.querySelectorAll('.acl-match, .dragging')) ui(el, getComputedStyle(el).outlineColor, g.bgOf(el), 'row outline');
  for (const el of document.querySelectorAll('.row-moved > td:first-child')) ui(el, getComputedStyle(el).borderLeftColor, g.bgOf(el), 'moved-row bar');
  for (const el of document.querySelectorAll('.alert-success, .alert-info, .alert-warning, .alert-danger')) {
    const content = getComputedStyle(el, '::before').content;
    if (content === 'none' || content === 'normal') fails.push(`alert icon ${g.desc(el)}: no ::before content`);
  }
  return { texts, uis, min, fails };
}

// Runs in the page after Tab: the focused element's ring against what is behind it, and whether an ancestor clips it.
function ringOfFocus() {
  const g = window.__g, el = document.activeElement, cs = getComputedStyle(el);
  const w = parseFloat(cs.outlineWidth), off = parseFloat(cs.outlineOffset) || 0;
  window.__tabbed = window.__tabbed || new Set();
  const out = { name: g.desc(el), style: cs.outlineStyle, width: w, ratio: 0, clipped: false, again: window.__tabbed.has(el) };
  window.__tabbed.add(el);
  if (cs.outlineStyle === 'none') return out;
  const behind = g.bgOf(el.parentElement);
  out.ratio = g.ratio(g.over(g.parse(cs.outlineColor), behind), behind);
  const r = el.getBoundingClientRect(), grow = Math.max(0, w + off);
  for (let n = el.parentElement; n && n !== document.body; n = n.parentElement) {
    const o = getComputedStyle(n);
    if (o.overflowX === 'visible' && o.overflowY === 'visible') continue;
    const b = n.getBoundingClientRect(), px = parseFloat(o.borderLeftWidth) || 0, py = parseFloat(o.borderTopWidth) || 0;
    const inner = { l: b.left + px, t: b.top + py, r: b.left + px + n.clientWidth, b: b.top + py + n.clientHeight };
    if (r.left - grow < inner.l - 0.5 || r.top - grow < inner.t - 0.5 || r.right + grow > inner.r + 0.5 || r.bottom + grow > inner.b + 0.5) { out.clipped = true; out.name += ` clipped by ${g.desc(n)} el[${[r.left, r.top, r.right, r.bottom].map(Math.round)}] inner[${[inner.l, inner.t, inner.r, inner.b].map(Math.round)}]`; }
  }
  return out;
}

// Runs in the page at phone width: touch targets, text size and the card tables. Returns lists of what is wrong.
function phoneChecks() {
  const g = window.__g, out = { targets: [], n: 0, fonts: [], minFont: 99, cards: [] };
  const TARGETS = '.btn:not(.grip), header a, input:not([type=checkbox]):not([type=radio]):not([type=hidden]), select, textarea, summary, label:has(> input[type=checkbox]), label:has(> input[type=radio])';
  for (const el of document.querySelectorAll(TARGETS)) {
    if (!g.shown(el) || el.matches('.skip-link')) continue;
    const r = el.getBoundingClientRect();
    out.n++;
    if (r.width < 43.5 || r.height < 43.5) out.targets.push(`${g.desc(el)} ${Math.round(r.width)}x${Math.round(r.height)}`);
    if (el.matches('input, select, textarea') && parseFloat(getComputedStyle(el).fontSize) < 15.99) out.targets.push(`${g.desc(el)} font ${getComputedStyle(el).fontSize} (iOS zooms below 16px)`);
    if (el.matches('.btn')) { // the label sits in the middle of the taller box (a link-button is not a flex box by itself)
      const range = document.createRange(); range.selectNodeContents(el);
      const t = range.getBoundingClientRect();
      if (t.height > 0 && Math.abs((t.top + t.bottom) / 2 - (r.top + r.bottom) / 2) > 3) out.targets.push(`${g.desc(el)} label off-centre by ${Math.round((t.top + t.bottom) / 2 - (r.top + r.bottom) / 2)}px`);
    }
  }
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const el = n.parentElement;
    if (!n.textContent.trim() || /^(SCRIPT|STYLE|OPTION|TITLE)$/.test(el.tagName) || !g.shown(el)) continue;
    const px = parseFloat(getComputedStyle(el).fontSize);
    out.minFont = Math.min(out.minFont, px);
    if (px < 11.99) out.fonts.push(`${g.desc(el)} ${px}px`);
  }
  for (const table of document.querySelectorAll('.table-stack')) {
    const head = table.querySelector('thead').getBoundingClientRect(), problems = [];
    if (head.width > 1 || head.height > 1) problems.push(`header row still visible (${head.width}x${head.height})`);
    const rows = [...table.querySelectorAll('tbody > tr')];
    if (!rows.length) continue; // an empty list has no card to judge
    const inDialog = !!table.closest('.plan-dialog');
    // a later column will mix an element and text in one cell: try it on the first row (text after the element is what a grid layout loses)
    const mixed = document.createElement('td');
    mixed.dataset.label = 'A long caption that wraps over several lines'; // taller than its one-line value: the cell must grow with it
    mixed.innerHTML = '<span>IOT</span> Espressif Inc. <b>x</b> tail';
    rows[0].append(mixed);
    for (const tr of rows) {
      if (getComputedStyle(tr).display !== 'block') problems.push('row is not a card');
      for (const td of tr.children) {
        const label = td.dataset.label, before = getComputedStyle(td, '::before').content;
        if (label !== undefined && before !== JSON.stringify(label + ': ')) problems.push(`cell "${label}" shows ${before}`);
        if (label === undefined && !td.querySelector('.btn') && td.colSpan === 1) problems.push(`cell without a label: ${g.desc(td)}`);
        if (td.getBoundingClientRect().right > innerWidth) problems.push('cell sticks out of the page');
        if (label !== undefined) { // the caption starts at the top of the cell content: its bottom must stay inside the cell
          const box = td.getBoundingClientRect(), css = getComputedStyle(td);
          const captionBottom = box.top + parseFloat(css.borderTopWidth) + parseFloat(css.paddingTop) + parseFloat(getComputedStyle(td, '::before').height);
          if (captionBottom > box.bottom + 0.5) problems.push(`caption of "${label.slice(0, 20)}" ends ${Math.round(captionBottom - box.bottom)}px below its cell`);
        }
        if (label !== undefined) { // every piece of content, text nodes included, starts in the value column
          const own = td.getBoundingClientRect(), valueLeft = own.left + parseFloat(getComputedStyle(td).paddingLeft), range = document.createRange();
          let first; // left edge of the first piece of content: nothing may start left of it
          for (const node of td.childNodes) {
            if (node.nodeType === 3 && !node.textContent.trim()) continue;
            range.selectNode(node);
            const rects = [...range.getClientRects()].filter(q => q.width > 0);
            if (first === undefined && rects.length) first = rects[0].left;
            for (const q of rects) if (q.left < Math.max(valueLeft, first) - 1) problems.push(`cell "${label}" has content under its caption (${Math.round(q.left)} < ${Math.round(valueLeft)})`);
            if (inDialog && label === 'MAC' && rects.length > 1) problems.push(`MAC split over ${rects.length} lines in the dialog`);
          }
        }
      }
    }
    mixed.remove();
    const labels = new Set([...table.querySelectorAll('td[data-label]')].map(td => td.dataset.label));
    const heads = [...table.querySelectorAll('thead th')].map(th => th.textContent.trim()).filter(Boolean);
    const first = [...rows[0].children];
    out.cards.push({ columns: table.querySelectorAll('thead th').length, labelled: first.filter(td => td.dataset.label !== undefined).length, unlabelled: first.filter(td => td.dataset.label === undefined).length, inDialog: !!table.closest('.plan-dialog'), name: g.desc(table).split(' "')[0], rows: rows.length, labels: [...labels], heads, problems });
  }
  return out;
}

const server = http.createServer((req, res) => {
  const f = path.join(DIST, req.url.split('?')[0]);
  const file = fs.existsSync(f) && fs.statSync(f).isFile() ? f : path.join(DIST, 'index.html');
  const types = { '.js': 'text/javascript', '.css': 'text/css', '.png': 'image/png', '.html': 'text/html' };
  res.writeHead(200, { 'content-type': types[path.extname(file)] || 'application/octet-stream' });
  res.end(fs.readFileSync(file));
});

// runs in the page: for each probe returns text colour, effective opaque background, ancestor opacity
function probe(sel) {
  const out = [];
  for (const el of document.querySelectorAll(sel.css)) {
    if (sel.not && el.matches(sel.not)) continue;
    const cs = getComputedStyle(el);
    const holder = sel.bgFrom ? el.closest(sel.bgFrom) : el;
    const bg = getComputedStyle(holder).backgroundColor;
    let opacity = 1;
    for (let n = el; n; n = n.parentElement) opacity *= parseFloat(getComputedStyle(n).opacity);
    const hatch = getComputedStyle(holder).backgroundImage !== 'none';
    out.push({ color: cs.color, bg, opacity, hatch, text: el.textContent.trim().slice(0, 20) });
  }
  return out;
}
const rgba = s => s.match(/[\d.]+/g).map(Number);

const PROBES = {
  'rule name': { css: '.master-table tbody .rule-name', bgFrom: 'td' },
  'rule sub': { css: '.master-table tbody .rule-sub', bgFrom: 'td' },
  'last used': { css: '.master-table tbody .last-used', bgFrom: 'td' },
  'last used note': { css: '.last-used-note', bgFrom: 'body' },
  'rule header': { css: '.master-table thead th.rule-col' },
  'grip': { css: '.master-table tbody .grip', bgFrom: 'td' },
  'accept glyph': { css: '.cell-accept [role=img]', bgFrom: 'td' },
  'reject glyph': { css: '.cell-reject [role=img]', bgFrom: 'td' },
  'unreachable glyph on reject shade': { css: '.cell-unreachable.shade-reject [role=img]', bgFrom: 'td' },
  'unreachable glyph on accept shade': { css: '.cell-unreachable.shade-accept [role=img]', bgFrom: 'td' },
  'disabled glyph': { css: '.cell-disabled [role=img]', bgFrom: 'td' },
  'shade cell text on reject shade': { css: '.shade-reject', not: '.cell-unreachable, .cell-none' },
  'legend accept': { css: '.legend .legend-cell.cell-accept' },
  'legend reject': { css: '.legend .legend-cell.cell-reject' },
  'legend shade': { css: '.legend .legend-cell.shade-reject' },
  'legend unreachable': { css: '.legend .legend-cell.cell-unreachable' },
  'legend disabled': { css: '.legend .legend-cell.cell-disabled' },
};

(async () => {
  await new Promise(r => server.listen(0, '127.0.0.1', r));
  const url = `http://127.0.0.1:${server.address().port}/ACL`;
  const br = await chromium.launch().catch(e => fail(`chromium did not launch (${String(e).split('\n')[0]}); set PLAYWRIGHT_BROWSERS_PATH`));
  let failures = 0;
  const check = (ok, msg) => { console.log(`${ok ? 'PASS' : 'FAIL'} ${msg}`); if (!ok) failures++; };
  // zero serious/critical axe violations; no rule is disabled (an AXE_SKIP env var would only be for local debugging, so none exists)
  const axeCheck = async (p, tag) => {
    await p.addScriptTag({ content: AXE });
    const v = await p.evaluate(() => axe.run(document, { resultTypes: ['violations'] }).then(r => r.violations.map(x => ({ id: x.id, impact: x.impact, nodes: x.nodes.slice(0, 3).map(n => n.target.join(' ')) }))));
    const bad = v.filter(x => x.impact === 'serious' || x.impact === 'critical');
    check(bad.length === 0, `${tag}: axe, no serious/critical violations ${bad.map(x => `${x.id} (${x.impact}) ${x.nodes.join(', ')}`).join(' | ')}`);
    if (v.length > bad.length) console.log(`  axe minor/moderate at ${tag}: ${v.filter(x => !bad.includes(x)).map(x => x.id).join(', ')}`);
  };
  {
    const assets = path.join(DIST, 'assets');
    const js = fs.readdirSync(assets).filter(f => f.endsWith('.js'));
    const entry = js.find(f => f.startsWith('index-'));
    const sizes = js.map(f => [f, gz(path.join(assets, f))]).sort((a, b) => b[1] - a[1]);
    console.log(`--- bundle: entry ${gz(path.join(assets, entry))} B gzip; largest chunk ${sizes[0][0]} ${sizes[0][1]} B; ${js.length} js chunks`);
    check(gz(path.join(assets, entry)) <= 70 * 1000, 'entry JS gzip <= 70 kB');
    const css = fs.readdirSync(assets).filter(f => f.endsWith('.css'));
    const cssGz = css.reduce((n, f) => n + gz(path.join(assets, f)), 0);
    console.log(`--- css: ${css.length} files, ${cssGz} B gzip total`);
    check(cssGz <= 15 * 1000, `CSS gzip total ${cssGz} B <= 15 kB`);
    check(js.length >= 10, `routes are lazy chunks (${js.length} js files)`);
    const images = fs.readdirSync(assets).filter(f => /\.(png|jpe?g|gif|webp|svg|ico)$/.test(f));
    const bigImg = images.filter(f => gz(path.join(assets, f)) > 30 * 1000);
    check(images.length > 0 && bigImg.length === 0, `${images.length} image(s), none over 30 kB gzip (${images.map(f => gz(path.join(assets, f))).join(', ')} B) ${bigImg.join(', ')}`);
    const ctx0 = await br.newContext();
    const p0 = await ctx0.newPage();
    const origin = url.slice(0, url.indexOf('/ACL'));
    const loaded = new Map(), bodies = [];
    p0.on('response', r => {
      if (!r.url().startsWith(origin) || r.url().includes('/api/')) return;
      bodies.push(r.body().then(b => loaded.set(r.url(), zlib.gzipSync(b).length), () => loaded.set(r.url(), 0)));
    });
    await p0.route('**/api/**', r => r.fulfill(fixture(r.request().url())));
    await p0.route('**/socket.io/**', r => r.abort());
    await p0.goto(url.replace('/ACL', '/'), { waitUntil: 'networkidle' });
    await Promise.all(bodies);
    await ctx0.close();
    const initial = [...loaded.values()].reduce((a, b) => a + b, 0);
    console.log(`--- initial transfer at /: ${initial} B gzip in ${loaded.size} responses`);
    // every script/stylesheet/modulepreload that dist/index.html names must have been counted (a lost body would under-count silently)
    const named = [...fs.readFileSync(path.join(DIST, 'index.html'), 'utf8').matchAll(/(?:src|href)="(\/assets\/[^"]+\.(?:js|css))"/g)].map(m => origin + m[1]);
    check(named.length >= 2 && named.every(u => (loaded.get(u) || 0) > 0), `initial transfer counted every asset named in index.html (${named.length}: ${named.filter(u => !(loaded.get(u) > 0)).join(', ') || 'none missing'})`);
    const mismatch = [...loaded].filter(([u, n]) => u.includes('/assets/') && n !== gz(path.join(DIST, new URL(u).pathname))).map(([u]) => u);
    check(mismatch.length === 0, `every counted /assets response equals its dist file's gzip size (${mismatch.join(', ') || 'all match'})`);
    check(initial > 20000 && initial <= 90 * 1000, `initial transfer at / ${initial} B gzip <= 90 kB`);
  }

  const SWATCH = `<div class="swatch">
    <div class="alert alert-success">Success alert</div><div class="alert alert-info">Info alert</div>
    <div class="alert alert-warning">Warning alert</div><div class="alert alert-danger">Danger alert</div>
    <span class="badge bg-success">ok</span> <span class="badge bg-danger">missing</span> <span class="badge bg-warning text-dark">differs</span> <span class="badge bg-secondary">unknown</span>
    <p><button class="btn btn-primary">Primary</button> <button class="btn btn-secondary">Secondary</button> <button class="btn btn-success">Enabled</button> <button class="btn btn-danger">Delete</button> <button class="btn btn-warning">Apply</button> <button class="btn btn-outline-secondary">Disabled</button> <button class="btn btn-link">Link button</button></p>
    <p class="text-muted">muted</p><p><span class="text-success">success</span> <span class="text-warning">warning</span> <span class="text-danger">danger</span> <a href="#x">a link</a></p>
    <input class="form-control" value="field"> <select class="form-select"><option>a</option></select>
    <table class="table table-striped table-sm"><tbody><tr class="table-dark"><td>row</td></tr><tr class="table-warning"><td>inactive row</td></tr><tr class="table-danger"><td>catch-all row</td></tr><tr class="table-secondary"><td>incomplete row</td></tr></tbody></table>
    <div class="card p-2">card</div></div>`;
  const WAIT = { '/candidates': 'main tbody tr', '/ACL': '.master-table tbody tr[data-id]', '/acl/raw': 'main tbody tr', '/configuration': 'main tbody tr', '/networks': '.proposal', '/history': '.history-table tbody tr' };
  const themeChecks = async (scheme, newCtx) => {
    const other = scheme === 'dark' ? 'light' : 'dark';
    const open = async (ctx, route = '/') => {
      const p = await ctx.newPage();
      await p.route('**/api/**', r => r.fulfill(fixture(r.request().url())));
      await p.route('**/socket.io/**', r => r.abort());
      await p.goto(url.replace('/ACL', route));
      await p.waitForSelector('main#main h1');
      return p;
    };
    const html = fs.readFileSync(path.join(DIST, 'index.html'), 'utf8');
    check(html.includes('<script>') && html.indexOf('<script>') < html.search(/rel="stylesheet"|type="module"/), `${scheme} dist/index.html runs the inline theme script before the stylesheet and the app`);
    for (const stored of [null, other]) {
      const expected = stored || scheme;
      const ctx = await newCtx({ viewport: { width: 1280, height: 800 } });
      await ctx.addInitScript(stored => {
        if (stored) localStorage.setItem('patyk-theme', stored);
        window.__sets = [];
        new MutationObserver(() => window.__sets.push({ t: performance.now(), v: document.documentElement.dataset.bsTheme }))
          .observe(document, { subtree: true, attributes: true, attributeFilter: ['data-bs-theme'] });
      }, stored);
      const p = await open(ctx);
      await p.waitForFunction(() => performance.getEntriesByName('first-paint').length > 0);
      const r = await p.evaluate(() => ({ sets: window.__sets, paint: performance.getEntriesByName('first-paint')[0].startTime }));
      check(r.sets.length >= 1 && r.sets.every(x => x.t < r.paint && x.v === expected), `${scheme} OS, stored ${stored}: theme "${expected}" set before first paint (${JSON.stringify(r.sets.map(x => [Math.round(x.t), x.v]))} vs paint ${Math.round(r.paint)}ms)`);
      await ctx.close();
    }
    const ctx = await newCtx({ viewport: { width: 1280, height: 800 } });
    const p = await open(ctx);
    const state = () => p.evaluate(() => ({
      attr: document.documentElement.dataset.bsTheme, stored: localStorage.getItem('patyk-theme'), pressed: document.querySelector('.theme-toggle').getAttribute('aria-pressed'),
      lum: window.__g.lum(window.__g.parse(getComputedStyle(document.body).backgroundColor)),
    }));
    const dark = s => s.lum < 0.1, light = s => s.lum > 0.5;
    const stripe = await p.evaluate(() => {
      const d = document.createElement('div');
      d.style.cssText = 'background:white;box-shadow:inset 0 0 0 9999px color-mix(in srgb, black 50%, transparent)';
      document.body.append(d);
      const b = window.__g.bgOf(d); d.remove(); return b.r;
    });
    check(Math.abs(stripe - 127.5) < 2, `${scheme} contrast model applies a color-mix() inset stripe (bg red ${stripe.toFixed(1)}, expected 127.5)`);
    let s0 = await state();
    check(s0.attr === scheme && s0.stored === null && s0.pressed === String(scheme === 'light') && (scheme === 'dark' ? dark(s0) : light(s0)), `${scheme} OS: first visit follows the OS (${JSON.stringify(s0)})`);
    await p.hover('.theme-toggle');
    await p.waitForTimeout(300); // Bootstrap's .btn transitions the border colour for 150ms
    const tb = await p.evaluate(() => window.__g.parse(getComputedStyle(document.querySelector('.theme-toggle')).borderTopColor).a);
    check(tb > 0, `${scheme} theme toggle keeps its border while hovered (alpha ${tb})`);
    await p.mouse.move(0, 0);
    await p.evaluate(() => document.activeElement.blur());
    for (let i = 0; i < 12 && !(await p.evaluate(() => document.activeElement.matches('.theme-toggle:focus-visible'))); i++) await p.keyboard.press('Tab');
    await p.waitForTimeout(300);
    const fb = await p.evaluate(() => { const b = document.querySelector('.theme-toggle'); return { fv: b.matches(':focus-visible'), a: window.__g.parse(getComputedStyle(b).borderTopColor).a }; });
    check(fb.fv && fb.a > 0, `${scheme} theme toggle keeps its border while keyboard-focused (focus-visible ${fb.fv}, alpha ${fb.a})`);
    await p.click('.theme-toggle');
    let s1 = await state();
    check(s1.attr === other && s1.stored === other && s1.pressed === String(other === 'light') && (other === 'dark' ? dark(s1) : light(s1)), `${scheme} OS: toggle switches to ${other} and saves it (${JSON.stringify(s1)})`);
    await p.reload(); await p.waitForSelector('main#main h1');
    s1 = await state();
    check(s1.attr === other && s1.stored === other && (other === 'dark' ? dark(s1) : light(s1)), `${scheme} OS: ${other} persists across a reload (${JSON.stringify(s1)})`);
    await p.click('header a[href="/history"]'); await p.waitForSelector('.history-page, main h1');
    s1 = await state();
    check(s1.attr === other, `${scheme} OS: ${other} persists after in-app navigation`);
    await p.click('.theme-toggle'); await p.reload(); await p.waitForSelector('main#main h1');
    s0 = await state();
    check(s0.attr === scheme && s0.stored === scheme, `${scheme} OS: toggling back persists ${scheme} (${JSON.stringify(s0)})`);
    await ctx.close();
  };
  for (const scheme of ['dark', 'light']) {
    console.log(`=== ${scheme} theme`);
    const newCtx = o => br.newContext({ colorScheme: scheme, ...o }).then(async ctx => { await ctx.addInitScript(`(${pageLib})()`); return ctx; });
    const HATCH = scheme === 'dark' ? [255, 0.25] : [0, 0.18];
    for (const [name, width] of [['1280', 1280], ['375', 375]]) {
      const ctx = await newCtx({ viewport: { width, height: 900 } });
      const p = await ctx.newPage();
      const errs = []; p.on('pageerror', e => errs.push(String(e)));
      await p.route('**/api/**', route => route.fulfill(fixture(route.request().url())));
      await p.route('**/socket.io/**', route => route.abort());
      await p.goto(url);
      await p.waitForSelector('.master-table tbody tr[data-id]');
      console.log(`--- ${scheme} ${width}px`);
      check(errs.length === 0, `${scheme} no page errors ${errs.join('; ')}`);
      for (const [label, sel] of Object.entries(PROBES)) {
        const items = await p.evaluate(`(${probe})(${JSON.stringify(sel)})`);
        check(items.length > 0, `${scheme} ${width} ${label}: found ${items.length} element(s)`);
        for (const it of items) {
          const fg = rgba(it.color), bg = rgba(it.bg);
          const opaque = bg.length < 4 || bg[3] === 1;
          let c = ratio(fg.slice(0, 3), bg.slice(0, 3));
          if (it.hatch) c = Math.min(c, ratio(fg.slice(0, 3), bg.slice(0, 3).map(v => v + (HATCH[0] - v) * HATCH[1]))); // the hatch tints the bg: 25% white (dark), 18% black (light)
          check(opaque && it.opacity === 1 && c >= MIN, `${scheme} ${width} ${label} "${it.text}": ${c.toFixed(2)}:1 opaque=${opaque} opacity=${it.opacity}`);
        }
      }
      const geo = await p.evaluate(() => {
        const box = s => document.querySelector(s).getBoundingClientRect();
        return { grip: box('.master-table tbody .grip-col').width, rule: box('.master-table tbody .rule-col').width, name: Math.max(...[...document.querySelectorAll('.rule-name')].map(e => e.getBoundingClientRect().width)), ruleRight: box('.master-table tbody .rule-col').right,
          sub: Math.min(...[...document.querySelectorAll('.rule-sub')].map(e => e.getBoundingClientRect().width - (() => { const r = document.createRange(); r.selectNodeContents(e); return r.getBoundingClientRect().width; })())), vw: innerWidth };
      });
      check(geo.grip <= 48, `grip column ${geo.grip}px <= 48`);
      check(geo.rule >= 144 && geo.name <= (width <= 576 ? 128 : 224), `rule column ${geo.rule}px (>=144), rule text at most ${geo.name}px`);
      check(geo.sub >= -1, `rule sub-line (full MAC) is not cut off (box minus text ${geo.sub}px)`);
      // 65%: the full MAC (about 164px) makes the rule column 172px, so grip+rule end at 63% of a phone; capping the MAC would give 55% but hide the part that tells MACs apart
      check(geo.ruleRight <= width * 0.65 || width > 576, `sticky block ends at ${geo.ruleRight}px of ${width}px`);
      const m = await p.evaluate(() => {
        const g = document.querySelector('.master-table tbody .grip').getBoundingClientRect();
        const fs = sel => [...document.querySelectorAll(sel)].map(e => parseFloat(getComputedStyle(e).fontSize));
        const un = document.querySelector('.master-table tbody tr.row-unreachable .rule-name');
        return {
          gw: g.width, gh: g.height,
          names: Math.min(...fs('.master-table tbody .rule-name')),
          heads: Math.min(...fs('.master-table thead th')),
          buttons: Math.min(...fs('.master-table tbody button, .master-table tbody a.btn')),
          rowMax: Math.max(...[...document.querySelectorAll('.master-table tbody tr')].map(r => r.getBoundingClientRect().height)),
          legendImg: getComputedStyle(document.querySelector('.legend .legend-cell.cell-disabled')).backgroundImage,
          unreachable: un ? getComputedStyle(un).textDecorationLine : null,
        };
      });
      check(m.gw >= 32 && m.gh >= 32, `grip ${m.gw}x${m.gh}px >= 32x32`);
      check(m.names >= 12 && m.heads >= 12 && m.buttons >= 12, `font sizes >= 12px: rule names ${m.names}, headers ${m.heads}, buttons ${m.buttons}`);
      check(width > 576 || m.rowMax <= 64, `master row height ${m.rowMax}px <= 64 (phone)`);
      check(m.legendImg !== 'none', `legend disabled sample keeps its hatch (${m.legendImg.slice(0, 30)})`);
      check(m.unreachable === 'line-through', `fully unreachable rule name is struck through (${m.unreachable})`);
      await p.screenshot({ path: path.join(OUT, `${scheme}-acl-${name}.png`), fullPage: true });
      if (width === 375) {
        // scrolled to just past the sticky columns, the whole twin badge must be on screen and unobscured
        const twins = await p.evaluate(() => [...document.querySelectorAll('.master-table .badge')].filter(b => /twin of|disagrees with/.test(b.textContent)).map(b => {
          const box = b.closest('.table-responsive');
          b.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'instant' }); // Bootstrap makes page scrolling smooth
          const edge = b.closest('tr').querySelector('.rule-col').getBoundingClientRect().right;
          box.scrollLeft += b.getBoundingClientRect().left - edge - 1;
          const r = b.getBoundingClientRect(), y = r.top + r.height / 2;
          const out = { text: b.textContent.trim(), width: r.width, room: box.getBoundingClientRect().right - edge,
            seen: r.left >= edge && r.right <= box.getBoundingClientRect().right && [r.left + 2, r.right - 2].every(x => document.elementFromPoint(x, y) === b) };
          box.scrollLeft = 0;
          return out;
        }));
        check(twins.length === 2 && twins.every(t => t.seen), `${scheme} /ACL @375: each twin badge is whole beside the sticky columns (${twins.map(t => `"${t.text}" ${t.width.toFixed(0)}px of ${t.room.toFixed(0)}px`).join('; ')})`);
        await p.evaluate(() => scrollTo({ top: 0, behavior: 'instant' }));
      }
      await p.evaluate(() => { document.querySelector('.table-responsive').scrollLeft = 9999; });
      await p.waitForTimeout(100);
      const sticky = await p.evaluate(() => {
        const td = document.querySelector('.master-table tbody tr:nth-child(4) .rule-col');
        scrollBy({ top: td.getBoundingClientRect().top - 300, behavior: 'instant' }); // elementFromPoint only sees the viewport; the page smooth-scrolls by default
        const r = td.getBoundingClientRect();
        return { left: r.left, onTop: document.elementFromPoint(r.left + 20, r.top + r.height / 2)?.closest('td') === td };
      });
      check(sticky.onTop, `rule column stays on top of scrolled cells (left ${Math.round(sticky.left)}px)`);
      await p.screenshot({ path: path.join(OUT, `${scheme}-acl-${name}-scrolled.png`), fullPage: true });
      await ctx.close();
    }
    {
      const ctx = await newCtx({ viewport: { width: 375, height: 800 } });
      const p = await ctx.newPage();
      await p.route('**/api/**', r => r.fulfill(fixture(r.request().url())));
      await p.route('**/socket.io/**', r => r.abort());
      await p.goto(url.replace('/ACL', '/candidates'));
      await p.waitForSelector('.candidates-page table tbody tr');
      console.log(`--- ${scheme} candidates 375px`);
      const mac = await p.evaluate(() => {
        const b = document.querySelector('.candidates-page td > .clickable'), r = b.getBoundingClientRect(), c = b.parentElement.getBoundingClientRect();
        const comment = document.querySelector('.candidates-page td input'), act = [...document.querySelectorAll('.candidates-page tbody tr:first-child .btn-danger, .candidates-page tbody tr:first-child .btn-success')].map(e => e.getBoundingClientRect());
        return { font: parseFloat(getComputedStyle(b).fontSize), w: r.width, h: r.height, cellW: c.width, input: parseFloat(getComputedStyle(comment).fontSize), page: parseFloat(getComputedStyle(document.querySelector('.candidates-page')).fontSize), act: act.map(a => [Math.round(a.width), Math.round(a.height), Math.round(a.top)]) };
      });
      check(mac.font >= 12 && mac.page >= 16 && mac.h >= 44 && mac.w >= mac.cellW - 125, `candidates MAC button ${mac.font}px text, page text ${mac.page}px (no shrink hack), ${Math.round(mac.w)}x${Math.round(mac.h)} target (cell ${Math.round(mac.cellW)} wide, 7rem label + gap beside it)`);
      // the caption is a float at the top of the cell content: its box (computed height) is placed from the cell's content edge and compared with the button box
      const cap = await p.evaluate(() => {
        const td = document.querySelector('.candidates-page td[data-label=MAC]'), b = td.firstElementChild.getBoundingClientRect(), t = td.getBoundingClientRect(), css = getComputedStyle(td);
        const top = t.top + parseFloat(css.borderTopWidth) + parseFloat(css.paddingTop), h = parseFloat(getComputedStyle(td, '::before').height);
        return { dc: Math.abs(top + h / 2 - (b.top + b.bottom) / 2), dt: Math.abs(top - b.top) };
      });
      check(cap.dc <= 2 && cap.dt <= 2, `candidates MAC caption and its button are aligned (centre delta ${cap.dc.toFixed(1)}px, top delta ${cap.dt.toFixed(1)}px, both <= 2px)`);
      check(mac.input >= 16, `candidates comment input text ${mac.input}px >= 16 (no iOS zoom)`);
      check(mac.act.length === 2 && mac.act.every(a => a[0] >= 44 && a[1] >= 44) && mac.act[0][2] === mac.act[1][2], `candidates Reject and Allow are 44px targets side by side (${JSON.stringify(mac.act)})`);
      await p.screenshot({ path: path.join(OUT, `${scheme}-candidates-375.png`), fullPage: true });
      await p.click('.candidates-page td > .clickable');
      await p.waitForSelector('.details-drawer h4');
      await axeCheck(p, `${scheme} /candidates @375 "This device" drawer open`);
      await ctx.close();
    }
    for (const width of [320, 375, 768, 1280]) {
      // no page scrolls sideways at any width (scrolling tables are inner regions); the History rollback and ACL plan dialogs are open too
      const ctx = await newCtx({ viewport: { width, height: 900 } });
      const probes = [...PAGES.map(route => [route, null]), ['/history', '.rollback'], ['/ACL', '.sync']];
      for (const [route, click] of probes) {
        const p = await ctx.newPage();
        await p.route('**/api/**', r => r.fulfill(fixture(r.request().url())));
        await p.route('**/socket.io/**', r => r.abort());
        await p.goto(url.replace('/ACL', route));
        await p.waitForSelector('main#main h1');
        if (WAIT[route]) await p.waitForSelector(WAIT[route]);
        if (route === '/history') await p.waitForSelector('.history-table .view');
        if (click) { await p.click(click); await p.waitForSelector('.plan-dialog'); }
        await p.waitForTimeout(100);
        if (width === 320) await p.screenshot({ path: path.join(OUT, `${scheme}-narrow${route.replace(/[^\w]+/g, '-')}${click ? '-dialog' : ''}-320.png`), fullPage: true });
        // the ACL extra table scrolls inside its .table-responsive wrapper above 576px; below it is a card table and must fit
        const o = await p.evaluate(() => ({ sw: document.documentElement.scrollWidth, vw: innerWidth, wide: [...document.querySelectorAll('main *, .plan-dialog *')].filter(e => e.getBoundingClientRect().right > innerWidth + 1 && !e.closest('[role=region], .visually-hidden, .table-stack thead') && !(innerWidth > 576 && e.closest('.table-responsive'))).slice(0, 3).map(e => window.__g.desc(e)) }));
        check(o.sw <= o.vw && o.wide.length === 0, `${scheme} ${route}${click ? ' + ' + click : ''} @${width}: no horizontal overflow (scrollWidth ${o.sw} of ${o.vw})${o.wide.length ? ' ' + o.wide.join(' | ') : ''}`);
        await p.close();
      }
      await ctx.close();
    }
    for (const [name, width] of [['375', 375], ['1280', 1280]]) {
      const ctx = await newCtx({ viewport: { width, height: 900 } });
      for (const route of PAGES) {
        const p = await ctx.newPage();
        const errs = []; p.on('pageerror', e => errs.push(String(e)));
        await p.route('**/api/**', r => r.fulfill(fixture(r.request().url())));
        await p.route('**/socket.io/**', r => r.abort());
        await p.goto(url.replace('/ACL', route));
        await p.waitForSelector('main#main h1');
        if (WAIT[route]) await p.waitForSelector(WAIT[route]);
        await p.waitForTimeout(150);
        const tag = `${scheme} ${route} @${width}`;
        await axeCheck(p, tag);
        const g = await p.evaluate(() => ({
          lang: document.documentElement.lang, apps: document.querySelectorAll('#app').length, h1: document.querySelectorAll('h1').length,
          nav: !!document.querySelector('header nav[aria-label]'), main: !!document.querySelector('main#main'),
          current: [...document.querySelectorAll('header a[aria-current=page]')].map(a => a.getAttribute('href')),
          header: getComputedStyle(document.querySelector('header')).position,
        }));
        check(errs.length === 0, `${tag}: no page errors ${errs.join('; ')}`);
        check(g.lang === 'en' && g.apps === 1 && g.h1 === 1, `${tag}: lang=${g.lang}, #app x${g.apps}, h1 x${g.h1}`);
        check(g.nav && g.main && g.header === 'sticky', `${tag}: header nav, main#main, sticky header`);
        const want = { '/': '/', '/candidates': '/candidates', '/ACL': '/acl', '/networks': '/networks', '/history': '/history', '/configuration': '/configuration' }[route];
        check(want ? g.current.join() === want : g.current.length === 0, `${tag}: aria-current ${g.current.join() || 'none'}`);
        await p.keyboard.press('Tab');
        const focus = await p.evaluate(() => document.activeElement.className + '|' + document.activeElement.getAttribute('href'));
        check(focus === 'visually-hidden-focusable skip-link|#main', `${tag}: first Tab focuses the skip link (${focus})`);
        if (route === '/acl/master/new' || route === '/edit/ccr/*1') {
          const gap = await p.evaluate(() => document.querySelector('button[type=submit]').getBoundingClientRect().top - document.querySelector('#action').getBoundingClientRect().bottom);
          check(gap >= 8, `${tag}: Save is ${Math.round(gap)}px below the Action field (>= 8)`);
        }
        if (route === '/ACL' || route === '/acl/raw') {
          const regions = await p.evaluate(() => [...document.querySelectorAll('[role=region][tabindex="0"][aria-label]')].map(e => e.getAttribute('aria-label')));
          check(regions.join() === (route === '/ACL' ? 'Master rules' : 'Raw ACL rules'), `${tag}: the scrolling table is a focusable labelled region (${regions})`);
        }
        if (route === '/ACL') {
          const cues = await p.evaluate(() => [...document.querySelectorAll('.iface-cell.cell-none[class*=shade-]')].map(td => getComputedStyle(td, '::before').content));
          check(cues.length > 0 && cues.every(c => c.startsWith('"\u2013"')), `${tag}: ${cues.length} shaded cells without a rule of their own carry a text dash besides the colour (${[...new Set(cues)]})`);
        }
        if (route === '/candidates') {
          const about = await p.evaluate(() => {
            const cell = document.querySelector('.candidates-page tbody tr .cand-about'), text = cell.textContent;
            return { text, own: cell.scrollWidth - cell.clientWidth, page: document.documentElement.scrollWidth - innerWidth, chip: !!document.querySelector('.candidates-page tbody tr td .badge.bg-info') };
          });
          check(about.text.includes('Hon Hai Precision Industry Co., Ltd. Taiwan') && about.text.includes('Alice--iPad-One-with-a-very-long-hostname') && about.text.includes('Seen before') && about.text.includes('Lease (static): 203.0.113.225'), `${tag}: the About cell of the rich candidate names vendor, hostname, history and lease`);
          check(about.own <= 0 && about.page <= 0 && about.chip, `${tag}: the About cell does not overflow (${about.own}px), the page has no horizontal scroll (${about.page}px) and the network chip shows (${about.chip})`);
        }
        if (width === 375) {
          const ph = await p.evaluate(phoneChecks);
          check(ph.targets.length === 0, `${tag}: ${ph.n} buttons, links and fields are >= 44x44 ${ph.targets.slice(0, 4).join(' | ')}`);
          check(ph.fonts.length === 0, `${tag}: all text >= 12px (smallest ${ph.minFont}px) ${ph.fonts.slice(0, 3).join(' | ')}`);
          const cardTables = { '/candidates': 'MAC,Interface,Seen,About,Comment', '/configuration': 'Name,Address,Type,Port,Username', '/history': 'Time,Change,Rules', '/ACL': 'Device,#,Comment,MAC,Interface,Action,State', '/networks': ['List,VLANs,SSIDs,Why,Network', 'Router,List,VLANs,SSIDs,State,Move', 'List,VLANs,SSIDs,Interfaces,Network'] };
          const wanted = [].concat(cardTables[route] || []);
          // /networks: one proposal table, a member table of each of the two networks, a list table of each of the two read routers
          check(ph.cards.length === (route === '/networks' ? 5 : wanted.length), `${tag}: ${ph.cards.length} card table(s)`);
          for (const c of ph.cards) {
            check(c.problems.length === 0 && c.rows >= 1 && wanted.includes(c.labels.join()), `${tag}: ${c.name} is ${c.rows} card(s) labelled ${c.labels.join('/')} ${c.problems.slice(0, 3).join(' | ')}`);
            check(c.columns === c.labelled + c.unlabelled, `${tag}: every column (${c.heads.join('/')}) is a card label (${c.labels.join('/')}) or the unlabelled action cell`);
          }
        } else {
          const rowDisplay = await p.evaluate(() => [...document.querySelectorAll('.table-stack tbody tr')].map(tr => getComputedStyle(tr).display));
          check(rowDisplay.every(d => d === 'table-row'), `${tag}: tables keep their table layout above phone width (${[...new Set(rowDisplay)]})`);
        }
        if (route === '/ACL') await p.screenshot({ path: path.join(OUT, `${scheme}-acl-shell-${name}.png`) });
        else await p.screenshot({ path: path.join(OUT, `${scheme}-page${route.replace(/[^\w]+/g, '-')}-${name}.png`), fullPage: true });
        // focus rings: Tab through the page; every ring is visible, >= 2px, >= 3:1 against what is behind it and not clipped
        const rings = [];
        for (let i = 0; i < 40; i++) {
          await p.keyboard.press('Tab');
          const r = await p.evaluate(ringOfFocus);
          if (r.name.startsWith('body')) break;
          if (r.again) rings.push(`${r.name} focused twice: Tab is stuck or loops`);
          if (r.style === 'none' || r.width < 2 || r.ratio < 3 || r.clipped) rings.push(`${r.name} style=${r.style} width=${r.width} ${r.ratio.toFixed(2)}:1 clipped=${r.clipped}`);
        }
        check(rings.length === 0, `${tag}: focus rings visible, >= 2px, >= 3:1, unclipped, and Tab never gets stuck ${rings.slice(0, 3).join(' | ')}`);
        if (route === '/ACL') await p.evaluate(() => {
          const rows = document.querySelectorAll('.master-table tbody tr');
          rows[1].classList.add('acl-match'); rows[2].classList.add('row-moved'); rows[3].classList.add('dragging');
        });
        await p.evaluate(`document.querySelector('main').insertAdjacentHTML('beforeend', ${JSON.stringify(SWATCH)})`);
        const sw = await p.evaluate(sweepPage);
        check(sw.fails.length === 0 && sw.texts > 3, `${tag}: contrast sweep, ${sw.texts} text and ${sw.uis} UI pairs, worst text ${sw.min.toFixed(2)}:1 ${sw.fails.slice(0, 4).join(' | ')}`);
        if (route === '/') await p.screenshot({ path: path.join(OUT, `${scheme}-swatch-${name}.png`), fullPage: true });
        await p.close();
      }
      await ctx.close();
    }
    for (const [name, width] of [['320', 320], ['375', 375], ['1280', 1280]]) {
      // the overlays the sweep otherwise never sees: RuleDetails drawer and PlanDialog (verdict changes) open on /ACL
      const ctx = await newCtx({ viewport: { width, height: 900 } });
      for (const [label, click, wait] of [['rule details', '.details-button', '.details-drawer h4'], ['plan dialog', '.sync', '.plan-dialog .verdict-changes']]) {
        const p = await ctx.newPage();
        await p.route('**/api/**', r => r.fulfill(fixture(r.request().url())));
        await p.route('**/socket.io/**', r => r.abort());
        await p.goto(url);
        await p.waitForSelector('.master-table tbody tr[data-id]');
        await p.click(click);
        await p.waitForSelector(wait);
        await p.waitForTimeout(150);
        const sw = await p.evaluate(sweepPage);
        check(sw.fails.length === 0 && sw.texts > 3, `${scheme} /ACL @${width} ${label} open: contrast sweep, ${sw.texts} text and ${sw.uis} UI pairs, worst ${sw.min.toFixed(2)}:1 ${sw.fails.slice(0, 4).join(' | ')}`);
        await p.screenshot({ path: path.join(OUT, `${scheme}-acl-${label.replace(' ', '-')}-${name}.png`) });
        if (width > 320) await axeCheck(p, `${scheme} /ACL @${width} ${label} open`);
        if (label === 'rule details') {
          const has = () => p.evaluate(() => !!document.activeElement.closest('.details-drawer'));
          check(await has(), `${scheme} /ACL @${width}: the open drawer has the focus after it rendered`);
          const dev = await p.evaluate(() => { const d = document.querySelector('.details-drawer'), s = d.querySelector('.sec-device'); return { text: s ? s.textContent : '', over: d.scrollWidth - d.clientWidth, first: d.querySelector('section') === s }; });
          check(dev.first && dev.text.includes('This device') && dev.text.includes('Hon Hai Precision Industry Co., Ltd. Taiwan (OUI 020000)') && dev.text.includes('203.0.113.225') && dev.over <= 0, `${scheme} /ACL @${width}: the drawer opens with "This device" first, with the vendor and the lease, and does not overflow (${dev.over}px)`);
          const escaped = [];
          for (const key of ['Tab', 'Shift+Tab']) for (let i = 0; i < 25; i++) {
            await p.keyboard.press(key);
            if (!(await has())) escaped.push(`${key} #${i}`);
          }
          check(escaped.length === 0, `${scheme} /ACL @${width}: 25 Tab and 25 Shift+Tab presses stay inside the drawer ${escaped.slice(0, 3).join(', ')}`);
          await p.keyboard.press('Escape');
          await p.waitForSelector('.details-drawer', { state: 'detached', timeout: 2000 }).catch(() => {});
          const back = await p.evaluate(() => ({ open: !!document.querySelector('.details-drawer'), focus: document.activeElement.className }));
          check(!back.open && back.focus.split(' ').includes('details-button'), `${scheme} /ACL @${width}: Escape closes the drawer and focus returns to its button (${back.open ? 'still open' : 'closed'}, focus ${back.focus})`);
        }
        if (label === 'plan dialog') {
          const focus = await p.evaluate(() => document.activeElement.matches('.plan-dialog[role=dialog][aria-modal=true]'));
          check(focus, `${scheme} /ACL @${width}: the open plan dialog has the focus`);
          if (width <= 375) {
            const ph = await p.evaluate(phoneChecks), c = ph.cards.find(x => x.inDialog);
            check(!!c && c.problems.length === 0 && c.rows === 1 && c.labels.join() === 'MAC,Interface,Change', `${scheme} /ACL @${width}: the dialog's verdict table is a labelled card ${c ? c.labels.join('/') + ' ' + c.problems.join(' | ') : 'missing'}`);
            check(ph.targets.length === 0 && ph.fonts.length === 0, `${scheme} /ACL @${width}: plan dialog targets >= 44 and text >= 12 ${ph.targets.concat(ph.fonts).slice(0, 3).join(' | ')}`);
          }
          const escaped = [];
          for (const key of ['Tab', 'Shift+Tab']) for (let i = 0; i < 25; i++) {
            await p.keyboard.press(key);
            if (!(await p.evaluate(() => !!document.activeElement.closest('.plan-dialog')))) escaped.push(`${key} #${i}`);
          }
          check(escaped.length === 0, `${scheme} /ACL @${width}: 25 Tab and 25 Shift+Tab presses stay inside the plan dialog ${escaped.slice(0, 3).join(', ')}`);
          await p.keyboard.press('Escape');
          await p.waitForSelector('.plan-dialog', { state: 'detached', timeout: 2000 }).catch(() => {});
          const back = await p.evaluate(() => ({ open: !!document.querySelector('.plan-dialog'), focus: document.activeElement.className }));
          check(!back.open && back.focus.split(' ').includes('sync'), `${scheme} /ACL @${width}: Escape closes the plan dialog and focus returns to the Sync button (${back.open ? 'still open' : 'closed'}, focus ${back.focus})`);
        }
        await p.close();
      }
      {
        // the preview is re-requested (and the dialog re-keyed) when a device is unticked: the old dialog's focus return must not pull focus out
        const p = await ctx.newPage();
        let n = 0;
        await p.route('**/api/**', async r => {
          if (r.request().method() !== 'POST' || !r.request().url().endsWith('/rollback')) return r.fulfill(fixture(r.request().url()));
          await new Promise(done => setTimeout(done, 200));
          r.fulfill({ json: { ...SYNC, state: `s${++n}`, warnings: [], devices: [{ device: 'ccr', ops: [{ cmd: '/x' }], verdict_changes: [] }, { device: 'ax3', ops: [{ cmd: '/y' }], verdict_changes: [] }] } });
        });
        await p.route('**/socket.io/**', r => r.abort());
        await p.goto(url.replace('/ACL', '/history'));
        await p.waitForSelector('.history-table .view');
        await p.focus('.rollback');
        await p.keyboard.press('Enter');
        await p.waitForSelector('.plan-dialog .pick-device');
        await p.focus('.plan-dialog .pick-device');
        await p.keyboard.press('Space');
        await p.waitForTimeout(1500);
        const where = await p.evaluate(() => ({ open: !!document.querySelector('.plan-dialog'), inside: !!document.activeElement.closest('.plan-dialog'), focus: document.activeElement.className }));
        check(n >= 2 && where.open && where.inside, `${scheme} /history @${width}: unticking a device re-previews (${n} previews) and focus stays in the open rollback dialog 1.5 s later (focus ${where.focus})`);
        await p.close();
      }
      await ctx.close();
    }
    for (const [name, width] of [['375', 375], ['1280', 1280]]) {
      // History with a snapshot opened: the viewed panel, DiffLines in all four colours, notes and details
      const ctx = await newCtx({ viewport: { width, height: 900 } });
      const p = await ctx.newPage();
      await p.route('**/api/**', r => r.fulfill(fixture(r.request().url())));
      await p.route('**/socket.io/**', r => r.abort());
      await p.goto(url.replace('/ACL', '/history'));
      await p.click('.history-table .view');
      await p.waitForSelector('.viewed .diff-lines .added');
      await p.evaluate(() => document.querySelectorAll('.viewed details').forEach(d => { d.open = true; }));
      await p.waitForFunction(() => document.getAnimations().length === 0);
      const sw = await p.evaluate(sweepPage);
      check(sw.fails.length === 0 && sw.texts > 3, `${scheme} /history @${width} snapshot open: contrast sweep, ${sw.texts} text and ${sw.uis} UI pairs, worst ${sw.min.toFixed(2)}:1 ${sw.fails.slice(0, 4).join(' | ')}`);
      await p.screenshot({ path: path.join(OUT, `${scheme}-history-open-${name}.png`), fullPage: true });
      await ctx.close();
    }
    for (const [name, width] of [['375', 375], ['1280', 1280]]) {
      // a full page of 50 snapshots puts the viewed panel and the error far below the fold: they must be brought into view, clear of the sticky header
      const ctx = await newCtx({ viewport: { width, height: 800 } });
      const p = await ctx.newPage();
      const rows = Array.from({ length: 50 }, (_, i) => ({ ...HISTORY[0], id: `id${i + 1}` }));
      await p.route('**/api/**', r => {
        const u = r.request().url().split('?')[0];
        if (u.endsWith('/api/history')) return r.fulfill({ json: rows, headers: { 'x-total-count': '50' } });
        if (u.includes('/api/history/id49')) return r.fulfill({ status: 404, json: { error: 'snapshot not found' } });
        return r.fulfill(fixture(u.replace(/\/id\d+/, '/id1')));
      });
      await p.route('**/socket.io/**', r => r.abort());
      await p.goto(url.replace('/ACL', '/history'));
      await p.waitForSelector('.history-table tbody tr:nth-child(50)');
      // smooth scrolling is on: wait until the page has stopped moving
      const settle = page => (page || p).evaluate(() => new Promise(done => { let last = -1, still = 0; const tick = () => { still = scrollY === last ? still + 1 : 0; last = scrollY; still >= 5 ? done() : requestAnimationFrame(tick); }; tick(); }));
      const seen = () => p.evaluate(() => {
        const h = document.querySelector('.viewed h4');
        const r = h.getBoundingClientRect();
        return { top: r.top, bottom: r.bottom, header: document.querySelector('header').getBoundingClientRect().bottom, vh: innerHeight, focused: document.activeElement === h };
      });
      const ok = v => v.top >= v.header && v.bottom <= v.vh && v.focused;
      for (const [label, index] of [['first', 0], ['last', 49]]) {
        await p.locator('.history-table .view').nth(index).click();
        await p.waitForSelector('.viewed h4');
        await settle();
        const v = await seen();
        check(ok(v), `${scheme} /history @${width}: View on the ${label} of 50 rows brings the panel heading into view and focuses it (top ${v.top.toFixed(0)}, header bottom ${v.header.toFixed(0)}, viewport ${v.vh}, focused ${v.focused})`);
      }
      await p.locator('.history-table .view').nth(48).click();
      await p.waitForSelector('.error');
      await settle();
      const e = await p.evaluate(() => { const r = document.querySelector('.error').getBoundingClientRect(); return { top: r.top, bottom: r.bottom, header: document.querySelector('header').getBoundingClientRect().bottom, vh: innerHeight }; });
      check(e.top >= e.header && e.bottom <= e.vh, `${scheme} /history @${width}: a failed View on a low row brings the error into view (top ${e.top.toFixed(0)}, header bottom ${e.header.toFixed(0)}, viewport ${e.vh})`);
      // a failed rollback from a low row: a failed apply (the list reload is slow, so the closing dialog's focus return runs while it is busy) and a failed re-preview inside the open dialog
      for (const mode of ['apply', 're-preview', 'success']) {
        const shown = mode === 'success' ? '.done' : '.error';
        const q = await ctx.newPage();
        let lists = 0, posts = 0;
        await q.route('**/api/**', async r => {
          const u = r.request().url().split('?')[0];
          if (u.endsWith('/api/history')) {
            if (++lists > 1) await new Promise(done => setTimeout(done, 400));
            return r.fulfill({ json: rows, headers: { 'x-total-count': '50' } });
          }
          if (u.endsWith('/rollback')) {
            if (++posts > 1) return r.fulfill(mode === 'success' ? { json: { success: true } } : { status: 502, json: { error: 'router error' } });
            return r.fulfill({ json: { ...SYNC, state: 's1', warnings: [], master_changes: [], verdict_changes: [], devices: [{ device: 'ccr', ops: [{ cmd: '/x' }], verdict_changes: [] }, { device: 'ax3', ops: [{ cmd: '/y' }], verdict_changes: [] }] } });
          }
          return r.fulfill(fixture(u.replace(/\/id\d+/, '/id1')));
        });
        await q.route('**/socket.io/**', r => r.abort());
        await q.goto(url.replace('/ACL', '/history'));
        await q.waitForSelector('.history-table tbody tr:nth-child(50)');
        await q.locator('.history-table .rollback').nth(48).click();
        await q.waitForSelector('.plan-dialog .pick-device');
        if (mode !== 're-preview') await q.click('.plan-dialog .confirm');
        else await q.locator('.plan-dialog .pick-device').nth(0).click();
        await q.waitForSelector(shown);
        await q.waitForTimeout(1500);
        await settle(q);
        const f = await q.evaluate(sel => { const el = document.querySelector(sel); const r = el.getBoundingClientRect(); return { top: r.top, bottom: r.bottom, header: document.querySelector('header').getBoundingClientRect().bottom, vh: innerHeight, hit: !!document.elementFromPoint(r.left + 20, (r.top + r.bottom) / 2)?.closest(sel), dialog: !!document.querySelector('.plan-dialog'), focused: document.activeElement === el }; }, shown);
        check(f.top >= f.header && f.bottom <= f.vh && f.hit && !f.dialog && f.focused, `${scheme} /history @${width}: a ${mode === 'success' ? 'successful' : 'failed'} rollback ${mode} from a low row leaves the ${mode === 'success' ? 'message' : 'error'} in view, focused and not behind a dialog (top ${f.top.toFixed(0)}, header bottom ${f.header.toFixed(0)}, viewport ${f.vh}, visible ${f.hit}, dialog open ${f.dialog}, focused ${f.focused})`);
        await q.close();
      }
      await ctx.close();
    }
    for (const route of ['/', '/ACL', '/acl/raw']) {
      for (const width of [280, 300, 320, 360, 375, 414, 768, 1280]) {
        // the MAC check row sizes to a MAC, it is not stretched across the page
        const ctx = await newCtx({ viewport: { width, height: 900 } });
        const p = await ctx.newPage();
        await p.route('**/api/**', r => r.fulfill(fixture(r.request().url())));
        await p.route('**/socket.io/**', r => r.abort());
        await p.goto(url.replace('/ACL', route));
        await p.waitForSelector('.mac-check .iface-select option[value="wifi131-2g"]', { state: 'attached' });
        await p.selectOption('.iface-select', 'wifi131-2g');
        await p.fill('.mac-input', 'AA:BB:CC:DD:EE:FF');
        const m = await p.evaluate(() => {
          const box = s => document.querySelector(s).getBoundingClientRect();
          const f = box('.mac-check .input-group');
          const sel = document.querySelector('.iface-select'), cs = getComputedStyle(sel), probe = document.createElement('canvas').getContext('2d');
          probe.font = `${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
          const room = sel.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
          return { w: f.width, left: f.left, right: f.right, text: probe.measureText('wifi131-2g').width, room, ownLine: box('.mac-input').width >= f.width - 1, mid: (f.left + f.right) / 2, mainMid: (box('main').left + box('main').right) / 2, input: box('.mac-input').width, select: box('.iface-select').width, inputFit: document.querySelector('.mac-input').scrollWidth <= document.querySelector('.mac-input').clientWidth, main: box('main').width, vw: innerWidth, sw: document.documentElement.scrollWidth, rem: parseFloat(getComputedStyle(document.documentElement).fontSize) };
        });
        if (width < 576) {
          // phone: 4 outer corners of the 2-line block rounded, the inner ones square, no seam between the lines, select flush left with the input
          const c = await p.evaluate(() => {
            const r = s => { const e = document.querySelector(s), cs = getComputedStyle(e), b = e.getBoundingClientRect(); return { rad: [cs.borderTopLeftRadius, cs.borderTopRightRadius, cs.borderBottomRightRadius, cs.borderBottomLeftRadius].map(parseFloat), l: b.left, t: b.top, b: b.bottom, pl: parseFloat(cs.paddingLeft) }; };
            return { i: r('.mac-input'), s: r('.iface-select'), b: r('.mac-check .btn') };
          });
          const R = 8, same = (a, b) => a.every((v, k) => (v > 0) === (b[k] > 0));
          check(same(c.i.rad, [R, R, 0, 0]) && same(c.s.rad, [0, 0, 0, R]) && same(c.b.rad, [0, 0, R, 0]), `${scheme} ${route} @${width}: phone MAC block rounds its 4 outer corners only (input ${c.i.rad}, select ${c.s.rad}, button ${c.b.rad})`);
          check(Math.abs(c.s.l - c.i.l) < 0.5 && Math.abs(c.i.b - c.s.t - 1) < 0.5 && Math.abs(c.i.b - c.b.t - 1) < 0.5, `${scheme} ${route} @${width}: select starts at the input's left edge (${c.s.l} vs ${c.i.l}) and the lines overlap by one border (input bottom ${c.i.b}, select top ${c.s.t}, button top ${c.b.t})`);
          check(c.s.pl === c.i.pl, `${scheme} ${route} @${width}: select text aligns with the MAC text (padding ${c.s.pl} vs ${c.i.pl})`);
        }
        const cap = 28 * m.rem;
        check(m.w <= cap + 1 && m.w <= m.main + 1 && m.sw <= m.vw && m.right <= m.vw, `${scheme} ${route} @${width}: MAC row ${Math.round(m.w)}px <= ${cap}px, inside the page, no horizontal scroll (scrollWidth ${m.sw})`);
        check(m.input >= 120 && m.text <= m.room, `${scheme} ${route} @${width}: MAC input ${Math.round(m.input)}px >= 120 and the selected "wifi131-2g" (${Math.round(m.text)}px) fits the select's ${Math.round(m.room)}px text room`);
        if (width < 576) check(m.ownLine, `${scheme} ${route} @${width}: phone row wraps, the MAC input has its own full-width line (${Math.round(m.input)} of ${Math.round(m.w)}px)`);
        if (route === '/' && width >= 576) check(Math.abs(m.mid - m.mainMid) <= 1.5, `${scheme} / @${width}: MAC row is centred on the Menu page (row middle ${Math.round(m.mid)}, content middle ${Math.round(m.mainMid)})`);
        check(m.inputFit, `${scheme} ${route} @${width}: a typed MAC (AA:BB:CC:DD:EE:FF) fits in the input without scrolling`);
        if (width > 600) check(m.w < m.main * 0.6, `${scheme} ${route} @${width}: MAC row ${Math.round(m.w)}px is well under the ${Math.round(m.main)}px content width`);
        await p.focus('.iface-select');
        await p.keyboard.press('Shift+Tab'); await p.keyboard.press('Tab');
        const ring = await p.evaluate(() => {
          const sel = document.querySelector('.iface-select'), btn = document.querySelector('.mac-check .btn'), cs = getComputedStyle(sel);
          const g = window.__g, behind = g.bgOf(sel);
          return { offset: parseFloat(cs.outlineOffset), width: parseFloat(cs.outlineWidth), ratio: g.ratio(g.over(g.parse(cs.outlineColor), behind), behind), vsButton: g.ratio(g.parse(cs.outlineColor), g.parse(getComputedStyle(btn).backgroundColor)), touches: sel.getBoundingClientRect().right + parseFloat(cs.outlineOffset) + parseFloat(cs.outlineWidth) > btn.getBoundingClientRect().left + 1.5 }; // the input group overlaps the borders by 1px
        });
        check(ring.offset <= -ring.width && ring.ratio >= 3 && !ring.touches, `${scheme} ${route} @${width}: interface select ring sits inside the select (offset ${ring.offset}, ${ring.ratio.toFixed(2)}:1 on the field), does not touch the accent Check button`);
        await p.locator('.mac-check').screenshot({ path: path.join(OUT, `${scheme}-macrow${route.replace(/[^\w]+/g, '-')}-${width}.png`) });
        await p.close();
        await ctx.close();
      }
    }
    for (const [route, table] of [['/ACL', '.master-table'], ['/ACL', '.extra-table'], ['/acl/raw', 'main table']]) for (const width of [375, 700, 800, 1280]) {
      // every Tab stop of a scrolling table outside its sticky columns is at least 90% visible (not under the sticky block, not clipped at the edge)
      const ctx = await newCtx({ viewport: { width, height: 900 } });
      const p = await ctx.newPage();
      await p.route('**/api/**', r => r.fulfill(fixture(r.request().url())));
      await p.route('**/socket.io/**', r => r.abort());
      await p.goto(url.replace('/ACL', route));
      await p.waitForSelector(`${table} tbody button`);
      await p.focus(`${table} tbody button`);
      const seen = [];
      const measure = () => p.evaluate(tbl => {
        const el = document.activeElement;
        if (!el.closest(tbl)) return null;
        if (el.closest('.grip-col, .rule-col')) return { skip: true };
        const box = el.getBoundingClientRect(), view = el.closest('.table-responsive').getBoundingClientRect();
        const rule = document.querySelector('.master-table thead .rule-col');
        const sticky = el.closest('.master-table') ? rule.getBoundingClientRect().right : 0;
        const visible = Math.max(0, Math.min(box.right, view.right) - Math.max(box.left, sticky, view.left));
        return { name: window.__g.desc(el), frac: visible / box.width };
      }, table);
      const first = await measure(); // the control focused before any Tab is checked too
      if (first && !first.skip) seen.push(first);
      for (let i = 0; i < 120; i++) {
        await p.keyboard.press('Tab');
        const r = await measure();
        if (!r) break;
        if (!r.skip) seen.push(r);
      }
      const bad = seen.filter(r => !(r.frac >= 0.9));
      check(seen.length >= (table === '.master-table' ? 20 : 1) && bad.length === 0, `${scheme} ${route} ${table} @${width}: ${seen.length} tab stops outside the sticky columns, ${bad.length} less than 90% visible ${bad.slice(0, 3).map(r => r.name + ' ' + r.frac.toFixed(2)).join(' | ')}`);
      await ctx.close();
    }
    {
      const ctx = await newCtx({ viewport: { width: 375, height: 500 } });
      const p = await ctx.newPage();
      await p.route('**/api/**', r => r.fulfill(fixture(r.request().url())));
      await p.route('**/socket.io/**', r => r.abort());
      await p.goto(url);
      await p.waitForSelector('main#main h1');
      const closed = await p.evaluate(() => getComputedStyle(document.querySelector('#shell-links')).display);
      await p.click('.shell-menu-button');
      const open = await p.evaluate(() => getComputedStyle(document.querySelector('#shell-links')).display);
      check(closed === 'none' && open === 'flex', `${scheme} phone menu hidden then shown (${closed} -> ${open})`);
      await axeCheck(p, `${scheme} /ACL @375 phone menu open`);
      const linkBoxes = await p.evaluate(() => [...document.querySelectorAll('#shell-links a')].map(a => { const r = a.getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; }));
      check(linkBoxes.length === 5 && linkBoxes.every(b => b[0] >= 44 && b[1] >= 44), `${scheme} the open phone menu's links are >= 44x44 (${JSON.stringify(linkBoxes)})`);
      for (let i = 0; i < 7; i++) await p.keyboard.press('Tab'); // menu button .. links .. theme toggle, then out of the nav
      const left = await p.evaluate(() => ({ display: getComputedStyle(document.querySelector('#shell-links')).display, inNav: !!document.activeElement.closest('nav') }));
      check(!left.inNav && left.display === 'none', `${scheme} Tab out of the open phone menu closes it (${JSON.stringify(left)})`);
      await p.click('.shell-menu-button');
      await p.screenshot({ path: path.join(OUT, `${scheme}-menu-open-375.png`) });
      await p.waitForTimeout(300);
      const hov = await p.evaluate(() => { const b = document.querySelector('.shell-menu-button'); return { hover: b.matches(':hover'), border: window.__g.parse(getComputedStyle(b).borderTopColor).a }; });
      check(hov.hover && hov.border > 0, `${scheme} Menu button keeps its border while hovered (hover ${hov.hover}, border alpha ${hov.border})`);
      await p.mouse.move(300, 450);
      await p.evaluate(() => document.activeElement.blur());
      await p.keyboard.press('Shift'); await p.focus('.shell-menu-button');
      await p.waitForTimeout(300);
      const fvm = await p.evaluate(() => { const b = document.querySelector('.shell-menu-button'); return { fv: b.matches(':focus-visible'), a: window.__g.parse(getComputedStyle(b).borderTopColor).a }; });
      check(fvm.fv && fvm.a > 0, `${scheme} Menu button keeps its border while keyboard-focused (focus-visible ${fvm.fv}, alpha ${fvm.a})`);
      await p.mouse.move(0, 0);
      await p.keyboard.press('Tab'); await p.keyboard.press('Escape');
      const closedByEsc = await p.evaluate(() => ({ display: getComputedStyle(document.querySelector('#shell-links')).display, focus: document.activeElement.className }));
      check(closedByEsc.display === 'none' && closedByEsc.focus.includes('shell-menu-button'), `${scheme} Escape closes the phone menu and focuses the Menu button (${JSON.stringify(closedByEsc)})`);
      await p.click('.shell-menu-button');
      await p.mouse.click(300, 450);
      check(await p.evaluate(() => getComputedStyle(document.querySelector('#shell-links')).display) === 'none', `${scheme} a click outside closes the phone menu`);
      await ctx.close();
    }
    for (const width of [375, 1280]) {
      const ctx = await newCtx({ viewport: { width, height: 900 } });
      const p = await ctx.newPage();
      await p.route('**/api/**', r => r.fulfill(fixture(r.request().url())));
      await p.route('**/socket.io/**', r => r.abort());
      await p.goto(url.replace('/ACL', '/history'));
      await p.waitForSelector('.history-table .view');
      await p.click('.rollback');
      await p.waitForSelector('.plan-dialog');
      await p.waitForTimeout(150);
      await axeCheck(p, `${scheme} /history @${width} rollback dialog open`);
      await ctx.close();
    }
    for (const width of [1280, 375, 320]) {
      // the device form: each test result, a field error, a failed save, the removal dialog and the messages
      const ctx = await newCtx({ viewport: { width, height: 900 } });
      const p = await ctx.newPage();
      let reply; // {status, json} or a promise of it: what the next device POST gets
      await p.route('**/api/**', async r => r.fulfill(r.request().method() === 'POST' && r.request().url().includes('/api/devices') ? await reply : fixture(r.request().url())));
      await p.route('**/socket.io/**', r => r.abort());
      await p.goto(url.replace('/ACL', '/configuration'));
      await p.waitForSelector('.add-device');
      const look = async (name, fullPage = true) => {
        const tag = `${scheme} /configuration ${name} @${width}`;
        await p.waitForTimeout(200);
        await axeCheck(p, tag);
        const o = await p.evaluate(() => ({ sw: document.documentElement.scrollWidth, vw: innerWidth }));
        check(o.sw <= o.vw, `${tag}: no horizontal scroll (${o.sw} <= ${o.vw})`);
        const c = await p.evaluate(sweepPage);
        check(c.fails.length === 0, `${tag}: ${c.texts} texts and ${c.uis} borders keep their contrast ${c.fails.slice(0, 3).join(' | ')}`);
        if (width <= 375) {
          const ph = await p.evaluate(phoneChecks);
          check(ph.targets.length === 0 && ph.fonts.length === 0, `${tag}: ${ph.n} targets >= 44x44, text >= 12px ${[...ph.targets, ...ph.fonts].slice(0, 4).join(' | ')}`);
        }
        await p.screenshot({ path: path.join(OUT, `${scheme}-device-${name}-${width}.png`), fullPage });
      };
      const focused = sel => p.evaluate(s => document.activeElement === document.querySelector(s), sel);
      await p.click('.add-device');
      check(await focused('#device-name'), `${scheme} /configuration @${width}: opening the form focuses the name`);
      await look('form-add');
      let answer;
      reply = new Promise(done => { answer = done; });
      await p.click('.test');
      await p.waitForSelector('text=Testing…');
      await look('testing');
      answer({ json: { success: true, result: 'ok', rules: 12 } });
      await p.waitForSelector('text=Connection works: 12 rules read.');
      check(await focused('.test'), `${scheme} /configuration @${width}: the focus returns to Test after its result`);
      await look('test-ok');
      for (const result of ['unreachable', 'auth_failed', 'host_key_rejected', 'read_failed', 'error']) {
        reply = { json: { success: false, result } };
        await p.click('.test');
        await p.waitForSelector('.test-error');
        await look(`test-${result}`);
      }
      reply = { status: 400, json: { success: false, error: 'address must be an IPv4 or IPv6 address or a host name', field: 'address' } };
      await p.click('.save');
      await p.waitForSelector('#error-address');
      const tied = await p.evaluate(() => { const i = document.querySelector('#device-address'), e = document.querySelector('#error-address'); return { focused: document.activeElement === i, ids: i.getAttribute('aria-describedby'), invalid: i.getAttribute('aria-invalid'), below: e.getBoundingClientRect().top >= i.getBoundingClientRect().bottom - 1 }; });
      check(tied.focused && tied.invalid === 'true' && (tied.ids || '').includes('error-address') && tied.below, `${scheme} /configuration @${width}: a field error is under its field, tied to it and focused (${JSON.stringify(tied)})`);
      await look('field-error');
      reply = { status: 502, json: { success: false, error: 'host_key_rejected' } };
      await p.click('.save');
      await p.waitForSelector('.form-error');
      check(await focused('.form-error'), `${scheme} /configuration @${width}: a failed save focuses its message`);
      await look('save-failed');
      await p.click('.cancel-form');
      await p.click('[aria-label="Edit ax3"]');
      await look('form-edit');
      reply = { json: { success: true, device: { name: 'ax3' }, loaded: false, in_history: true } };
      await p.click('.save');
      await p.waitForSelector('.done');
      check(await focused('.done'), `${scheme} /configuration @${width}: a save focuses the success message`);
      await look('saved');
      await p.click('[aria-label="Remove ccr"]');
      await p.waitForSelector('.plan-dialog');
      const inside = () => p.evaluate(() => !!document.activeElement.closest('.plan-dialog'));
      let kept = await inside();
      for (let i = 0; i < 4; i++) { await p.keyboard.press('Tab'); kept = kept && await inside(); }
      check(kept, `${scheme} /configuration @${width}: the removal dialog takes the focus and Tab stays inside`);
      await look('remove-dialog', false);
      await p.keyboard.press('Escape');
      check(await focused('[aria-label="Remove ccr"]'), `${scheme} /configuration @${width}: Escape closes the dialog and focuses Remove again`);
      let release;
      reply = new Promise(done => { release = done; });
      await p.click('[aria-label="Remove ccr"]');
      await p.click('.plan-dialog .confirm');
      await p.waitForSelector('.plan-dialog >> text=Removing…');
      await p.keyboard.press('Escape');
      await p.keyboard.press('Tab');
      const held = await p.evaluate(() => ({ open: !!document.querySelector('.plan-dialog'), cancel: document.querySelector('.plan-dialog .cancel')?.disabled, inside: !!document.activeElement.closest('.plan-dialog') }));
      check(held.open && held.cancel && held.inside, `${scheme} /configuration @${width}: a running removal keeps the dialog, its Cancel is disabled and the focus stays in (${JSON.stringify(held)})`);
      await look('removing', false);
      release({ json: { success: true } });
      await p.waitForSelector('text=ccr removed.');
      check(await focused('.done'), `${scheme} /configuration @${width}: a removal focuses the success message`);
      await look('removed');
      if (width === 375) {
        await p.setViewportSize({ width, height: 568 });
        await p.click('.add-device');
        const gap = () => p.evaluate(() => document.querySelector('#device-name').getBoundingClientRect().top - document.querySelector('header').getBoundingClientRect().bottom);
        // Name half under the header, then Save without scrolling to the button
        await p.evaluate(() => scrollBy({ top: document.querySelector('#device-name').getBoundingClientRect().top - 22, behavior: 'instant' }));
        const before = await gap();
        reply = { status: 400, json: { success: false, error: 'name must be 1 to 40 printable characters', field: 'name' } };
        await p.evaluate(() => { document.activeElement.blur(); document.querySelector('.save').click(); });
        await p.waitForSelector('#error-name');
        await p.waitForTimeout(500);
        const after = await gap();
        check(before < 0 && after >= 0 && await focused('#device-name'), `${scheme} /configuration @375x568: the refused field comes out from under the header (${Math.round(before)}px -> ${Math.round(after)}px below it)`);
      }
      await ctx.close();
    }
    for (const width of [1280, 375]) {
      // no router: every page loads, says so and links to Configuration
      const none = url => {
        const u = url.split('?')[0].replace(/^https?:\/\/[^/]+/, '');
        if (u === '/api/configuration') return { json: { ...CONFIG, devices: [] } };
        if (u === '/api/candidates' || u === '/api/acl') return { json: [] };
        if (u === '/api/master') return { json: { ...MASTER, devices: [], status: Object.fromEntries(MASTER.rules.map(x => [x.id, {}])), extra: {}, order_drift: {}, errors: {} } };
        if (u === '/api/master/inconsistencies') return { json: { findings: [], safe: 0 } };
        if (u === '/api/networks') return { json: { ...NETWORKS, devices: [], proposals: [], pending: 0, links: [], networks: NETWORKS.networks.map(n => ({ ...n, members: [], missing_on: [] })) } };
        if (u === '/api/master/import/preview') return { status: 409, json: { success: false, error: 'no_devices' } };
        if (u.startsWith('/api/acl/rule/')) return { status: 404, json: { success: false, error: 'rule not found' } };
        return fixture(url);
      };
      const ctx = await newCtx({ viewport: { width, height: 900 } });
      for (const route of PAGES) {
        const tag = `${scheme} no devices ${route} @${width}`;
        const p = await ctx.newPage();
        const errors = [];
        p.on('pageerror', e => errors.push(String(e)));
        await p.route('**/api/**', r => r.fulfill(none(r.request().url())));
        await p.route('**/socket.io/**', r => r.abort());
        await p.goto(url.replace('/ACL', route));
        await p.waitForSelector('main#main h1');
        if (route === '/configuration') await p.waitForSelector('.no-devices');
        else await p.waitForSelector('.no-routers a[href="/configuration"]');
        if (route === '/acl/import') await p.waitForSelector('text=Patyk is not managing any router; check');
        await p.waitForTimeout(200);
        const state = await p.evaluate(() => ({ banner: !!document.querySelector('.no-routers'), live: !!document.querySelector('.no-routers')?.closest('[role=status]'), sw: document.documentElement.scrollWidth, vw: innerWidth }));
        check(route === '/configuration' ? !state.banner : state.banner && state.live, `${tag}: the banner is in a live region on every page but Configuration (${state.banner})`);
        check(!errors.length && state.sw <= state.vw, `${tag}: no page error, no horizontal scroll (${state.sw} <= ${state.vw}) ${errors.join(' | ')}`);
        if (route === '/ACL') check(await p.evaluate(() => [...document.querySelectorAll('.reorder, .sync')].every(b => b.disabled)), `${tag}: the plan buttons are disabled`);
        await axeCheck(p, tag);
        const c = await p.evaluate(sweepPage);
        check(c.fails.length === 0, `${tag}: ${c.texts} texts and ${c.uis} borders keep their contrast ${c.fails.slice(0, 3).join(' | ')}`);
        if (width === 375) {
          const ph = await p.evaluate(phoneChecks);
          check(ph.targets.length === 0 && ph.fonts.length === 0, `${tag}: ${ph.n} targets >= 44x44, text >= 12px ${[...ph.targets, ...ph.fonts].slice(0, 4).join(' | ')}`);
        }
        await p.screenshot({ path: path.join(OUT, `${scheme}-none${route.replace(/[^\w]+/g, '-')}-${width}.png`), fullPage: true });
        await p.close();
      }
      await ctx.close();
    }
    for (const reduce of [false, true]) {
      // prefers-reduced-motion: no transition or animation runs longer than 0.01ms; the same probe sees Bootstrap's 150ms transitions without the preference
      const ctx = await newCtx({ viewport: { width: 1280, height: 900 }, reducedMotion: reduce ? 'reduce' : 'no-preference' });
      const longest = [];
      for (const route of ['/', '/candidates', '/ACL', '/history']) {
        const p = await ctx.newPage();
        await p.route('**/api/**', r => r.fulfill(fixture(r.request().url())));
        await p.route('**/socket.io/**', r => r.abort());
        await p.goto(url.replace('/ACL', route));
        await p.waitForSelector('main#main h1');
        if (WAIT[route]) await p.waitForSelector(WAIT[route]);
        longest.push(await p.evaluate(() => {
          const secs = v => Math.max(...v.split(',').map(x => parseFloat(x) * (x.trim().endsWith('ms') ? 0.001 : 1)));
          let max = 0, who = '';
          for (const el of document.querySelectorAll('*')) for (const pseudo of [null, '::before', '::after']) {
            const cs = getComputedStyle(el, pseudo);
            const d = Math.max(secs(cs.transitionDuration), secs(cs.animationDuration));
            if (d > max) { max = d; who = window.__g.desc(el); }
          }
          return { max, who };
        }));
        await p.close();
      }
      const worst = longest.reduce((a, b) => (b.max > a.max ? b : a));
      check(reduce ? worst.max <= 0.00001 : worst.max >= 0.1, `${scheme} ${reduce ? 'reduced motion: no transition or animation longer than 0.01ms' : 'without the preference the probe finds the 150ms transitions'} (longest ${worst.max * 1000}ms on ${worst.who})`);
      await ctx.close();
    }
    for (const width of [1280, 375]) {
      // the sticky header must paint above the ACL sticky columns when the page scrolls under it
      const ctx = await newCtx({ viewport: { width, height: 300 } });
      const p = await ctx.newPage();
      await p.route('**/api/**', r => r.fulfill(fixture(r.request().url())));
      await p.route('**/socket.io/**', r => r.abort());
      await p.goto(url);
      await p.waitForSelector('.master-table tbody tr[data-id]');
      await p.evaluate(() => { document.querySelector('.table-responsive').scrollLeft = 9999; });
      const hit = await p.evaluate(() => {
        const td = document.querySelector('.master-table tbody tr:nth-child(2) .rule-col');
        window.scrollTo({ top: td.getBoundingClientRect().top + scrollY - 20, behavior: 'instant' });
        const t = td.getBoundingClientRect(), h = document.querySelector('header').getBoundingClientRect();
        const y = Math.min(h.bottom - 5, t.bottom - 1);
        const top = document.elementFromPoint(t.left + 20, y);
        return { overlap: t.top < h.bottom && t.bottom > h.top, inHeader: !!top.closest('header'), headerBottom: h.bottom, tdTop: t.top };
      });
      check(hit.overlap && hit.inHeader, `${scheme} ${width}px: sticky header paints above a sticky rule column (td top ${Math.round(hit.tdTop)}, header bottom ${Math.round(hit.headerBottom)})`);
      await p.screenshot({ path: path.join(OUT, `${scheme}-acl-header-over-sticky-${width}.png`) });
      await ctx.close();
    }
    for (const width of [1280, 375]) {
      // page CSS must not depend on which lazy routes were visited before: fresh load === after visiting every route
      const ctx = await newCtx({ viewport: { width, height: 900 } });
      const open = async route => {
        const p = await ctx.newPage();
        await p.route('**/api/**', r => r.fulfill(fixture(r.request().url())));
        await p.route('**/socket.io/**', r => r.abort());
        await p.goto(url.replace('/ACL', route));
        return p;
      };
      const snap = async p => {
        await p.waitForSelector('main#main h1');
        await p.waitForTimeout(300);
        return JSON.stringify(await p.evaluate(SNAP_SELECTORS => {
          const props = ['display', 'width', 'height', 'whiteSpace', 'overflow', 'textOverflow', 'cursor', 'color', 'fontSize', 'tableLayout', 'padding', 'backgroundColor', 'fontWeight', 'margin', 'borderTopWidth', 'borderTopStyle', 'borderTopColor', 'outlineStyle', 'outlineWidth'];
          const out = { main: document.querySelector('main').getBoundingClientRect().height };
          for (const sel of SNAP_SELECTORS) {
            const el = document.querySelector('main ' + sel);
            if (!el) continue;
            out.matched = (out.matched || []).concat(sel);
            const cs = getComputedStyle(el);
            out[sel] = Object.fromEntries(props.map(k => [k, cs[k]]));
          }
          return out;
        }, SNAP_SELECTORS));
      };
      const fresh = {};
      for (const route of PAGES) { const p = await open(route); fresh[route] = await snap(p); await p.close(); }
      const p = await open('/');
      const nav = r => p.evaluate(r => document.querySelector('#app').__vue_app__.config.globalProperties.$router.push(r), r);
      const hit = new Set(Object.values(fresh).flatMap(j => JSON.parse(j).matched));
      const missed = SNAP_SELECTORS.filter(x => !hit.has(x));
      check(!missed.length, `${scheme} ${width}px: every cross-visit selector matches a real element on some page${missed.length ? ' (missing: ' + missed.join(', ') + ')' : ''}`);
      let same = 0;
      for (const route of [...PAGES, ...PAGES.slice().reverse()]) {
        await nav(route);
        const got = await snap(p);
        if (got === fresh[route]) same++; else console.log(`  ${route} differs:\n   fresh ${fresh[route]}\n   session ${got}`);
      }
      check(same === PAGES.length * 2, `${scheme} ${width}px: ${same}/${PAGES.length * 2} pages look the same after visiting other routes as on a fresh load`);
      if (width === 1280) {
        await nav('/acl/raw');
        await p.waitForSelector('.mac-address');
        const w = () => p.evaluate(() => document.querySelector('.mac-address').getBoundingClientRect().width);
        const before = await w();
        await p.dblclick('td:has(.mac-address)');
        const after = await w();
        check(before <= 71 && after > before, `${scheme} raw ACL MAC is truncated (${Math.round(before)}px) and a double click expands it (${Math.round(after)}px)`);
      }
      await ctx.close();
    }
    await themeChecks(scheme, newCtx);
  }
  await br.close(); server.close();
  console.log(failures ? `${failures} FAILED` : 'ALL PASSED');
  process.exit(failures ? 1 : 0);
})();
