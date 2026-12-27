<template>
  <div class="details-overlay" @click.self="$emit('close')">
    <aside ref="drawer" tabindex="-1" class="details-drawer p-3" role="dialog" aria-modal="true" aria-labelledby="details-title">
      <div class="d-flex justify-content-between align-items-start mb-3">
        <h4 id="details-title" class="details-title mb-0">{{ title }}</h4>
        <button class="btn btn-secondary btn-lg close-details" aria-label="Close" @click="$emit('close')">&times;</button>
      </div>
      <div v-if="error" class="alert alert-danger details-error">{{ error }}</div>
      <p v-if="!details && !error" class="text-muted loading">Loading&hellip;</p>
      <template v-if="details">
        <section v-if="facts.length" class="sec-device mb-3">
          <h5>This device</h5>
          <ul class="list-unstyled mb-0">
            <li v-for="f in facts" :key="f.label" class="device-fact"><span class="text-muted">{{ f.label }}:</span> {{ f.text }}</li>
          </ul>
        </section>

        <section v-if="details.rules.length" class="sec-rules mb-3">
          <h5>Rules in the master list</h5>
          <div v-for="entry in details.rules" :key="entry.rule.id" :class="['master-rule', 'mb-2', { 'focused-rule': entry.rule.id === details.focus }]">
            <div><strong>#{{ entry.number }}</strong> {{ describe(entry.rule) }}</div>
            <div class="rule-status">
              <span v-for="(state, device) in entry.status" :key="device" :class="['badge', 'me-1', 'text-wrap', stateBadge(state)]">
                {{ device }}: {{ stateText(state, state.other) }}<template v-if="state.fields"> ({{ state.fields.join(', ') }})</template>
              </span>
            </div>
            <ul v-if="Object.values(entry.status).some(s => s.last_used !== undefined)" class="last-used list-unstyled mb-0 small">
              <template v-for="(state, device) in entry.status" :key="device">
                <li v-if="state.last_used !== undefined">{{ device }}: {{ lastUsedText(state, true) }}</li>
              </template>
            </ul>
            <div v-if="entry.origin" class="rule-origin text-muted">{{ originText(entry.origin) }}</div>
          </div>
          <p class="last-used-note text-muted small mb-0">Last used comes from each router's log and rule counters, so older use may not show.</p>
        </section>

        <section v-if="details.connected.length" class="sec-now mb-3">
          <h5>Connected now</h5>
          <p v-for="c in details.connected" :key="c.device + c.ap" class="connected mb-1">
            {{ c.device }} / {{ c.ap }}<template v-if="c.ssid"> ({{ c.ssid }})</template><template v-if="c.signal !== null">, signal {{ c.signal }} dBm</template>, since {{ c.since }}
          </p>
          <p v-if="details.poll.time" class="text-muted mb-0">as of the poll at {{ details.poll.time }}</p>
        </section>

        <section v-if="details.sighting" class="sec-last mb-3">
          <h5>Last seen</h5>
          <p v-if="sighting.last_seen" class="last-seen mb-1">
            {{ sighting.last_seen }} on {{ sighting.device }} / {{ sighting.ap }}<template v-if="sighting.ssid"> ({{ sighting.ssid }})</template><template v-if="sighting.signal !== null">, signal {{ sighting.signal }} dBm</template>
          </p>
          <p v-else class="last-seen mb-1 text-muted">Not seen on wifi.</p>
          <p v-if="leaseText" class="lease mb-1">{{ leaseText }}</p>
          <p class="first-seen text-muted mb-0">First seen by Patyk {{ sighting.first_seen }} (approximate).</p>
        </section>

        <section v-if="details.sessions.length" class="sec-sessions mb-3">
          <h5>Connection history</h5>
          <ul class="sessions list-unstyled mb-1">
            <li v-for="s in shownSessions" :key="s.device + s.started + s.ap" class="session">
              {{ s.started }} &ndash; {{ s.ended || 'now' }} {{ s.device }} / {{ s.ap }}<template v-if="s.ssid"> ({{ s.ssid }})</template>
            </li>
          </ul>
          <button v-if="details.sessions.length > SESSIONS_SHOWN" class="btn btn-secondary btn-sm toggle-sessions" @click="showAll = !showAll">
            {{ showAll ? 'Show fewer' : `Show all ${details.sessions.length}` }}
          </button>
        </section>

        <section v-if="details.device_rules.length" class="sec-device-rules mb-3">
          <h5>Rules on the routers</h5>
          <ul class="list-unstyled mb-0">
            <li v-for="r in details.device_rules" :key="r.device + r.id" class="device-rule">
              {{ r.device }} #{{ r.number }}: {{ describe(r) }}
              <span :class="['badge', r.in_master ? 'bg-success' : 'bg-warning text-dark']">{{ r.in_master ? 'in master' : 'not in master' }}</span>
            </li>
          </ul>
        </section>

        <section v-if="details.findings.length" class="sec-findings mb-3">
          <h5>Problems</h5>
          <ul class="mb-0">
            <li v-for="f in details.findings" :key="f.id" class="finding">{{ f.description }}</li>
          </ul>
        </section>

        <section v-if="details.snapshots.length" class="sec-snapshots mb-3">
          <h5>Changes that named this MAC</h5>
          <ul class="list-unstyled mb-0">
            <li v-for="s in details.snapshots" :key="s.id" class="snapshot">
              <router-link to="/history">{{ formatTime(s.time) }}</router-link> {{ s.summary }}
            </li>
          </ul>
        </section>

        <section v-if="details.candidate" class="sec-candidate mb-3">
          <h5>Rejected by a router</h5>
          <p class="candidate mb-0">
            {{ details.candidate.device }} on {{ details.candidate.interface }} at {{ details.candidate.timestamp }}: {{ details.candidate.detail }}
          </p>
        </section>
      </template>

      <footer class="poll-footer border-top pt-2">
        <p class="poll-time mb-1 text-muted">
          <template v-if="status && status.time">Last poll {{ status.time }}.</template>
          <template v-else-if="status">No poll has finished yet.</template>
          <template v-if="status && status.next"> Next poll {{ status.next }}.</template>
        </p>
        <p v-for="(result, device) in failedDevices" :key="device" class="poll-error text-warning mb-1">{{ device }}: {{ result }}</p>
        <p v-if="pollMessage" class="poll-message mb-1">{{ pollMessage }}</p>
        <button v-if="status && status.enabled" class="btn btn-primary poll-now" :disabled="waiting" @click="pollNow">
          {{ waiting ? 'Polling…' : 'Poll now' }}
        </button>
        <span v-else-if="status" class="poller-off text-muted">Polling is off.</span>
      </footer>
    </aside>
  </div>
</template>

<script>
import axios from 'axios';
import { keepFocusInside, lastOpener, restoreFocus } from '@/dialogFocus';
import { errorText } from '@/applyError';
import { deviceFacts } from '@/insights';
import { describe, formatTime, lastUsedText, originText, stateBadge, stateText } from '@/describeRule';

const SESSIONS_SHOWN = 10;
const POLL_CHECK_MS = 1000;
const POLL_CHECKS = 60;

export default {
  props: {
    ruleId: { type: String, default: null },
    mac: { type: String, default: null },
  },
  emits: ['close'],
  data() {
    return {
      stateBadge,
      stateText,
      lastUsedText,
      SESSIONS_SHOWN,
      details: null,
      status: null,
      error: '',
      showAll: false,
      waiting: false,
      pollMessage: '',
      timer: null,
      closed: false,
      opener: null,
    };
  },
  computed: {
    url() {
      return this.ruleId
        ? `/api/master/rule/${encodeURIComponent(this.ruleId)}/details`
        : `/api/mac/${encodeURIComponent(this.mac)}/details`;
    },
    title() {
      if (!this.details) return 'Details';
      return this.details.mac || 'Rule without a MAC';
    },
    sighting() {
      return this.details.sighting;
    },
    leaseText() {
      const s = this.sighting;
      if (!s.ip && !s.hostname) return '';
      const head = [s.ip, s.hostname, s.lease_status && `(${s.lease_status})`].filter(Boolean).join(' ');
      return s.lease_seen ? `${head}, lease seen ${s.lease_seen}` : head;
    },
    facts() {
      return this.details.insights ? deviceFacts(this.details.insights, this.details.mac) : [];
    },
    shownSessions() {
      return this.showAll ? this.details.sessions : this.details.sessions.slice(0, SESSIONS_SHOWN);
    },
    failedDevices() {
      const devices = this.status ? this.status.devices : {};
      return Object.fromEntries(Object.entries(devices).filter(([, result]) => result !== 'ok'));
    },
  },
  watch: {
    url() {
      this.details = null;
      this.load();
    },
  },
  mounted() {
    this.opener = lastOpener();
    this.focusDrawer();
    window.addEventListener('keydown', this.onKey);
    this.loadStatus();
    return this.load();
  },
  beforeUnmount() {
    window.removeEventListener('keydown', this.onKey);
    this.closed = true;
    clearTimeout(this.timer);
    restoreFocus(this.opener);
  },
  methods: {
    describe,
    formatTime,
    originText,

    onKey(event) {
      if (event.key === 'Escape') this.$emit('close');
      if (event.key === 'Tab') keepFocusInside(event, this.$refs.drawer);
    },

    load() {
      const url = this.url;
      this.error = '';
      this.showAll = false;
      return axios.get(url)
        .then(response => {
          if (url === this.url) this.details = response.data;
        })
        .catch(error => {
          if (url === this.url) this.error = errorText(error);
        })
        .then(() => this.$nextTick(this.focusDrawer));
    },

    // the parent's re-render can move the overlay node and drop the focus to <body>; take it back unless it is already inside
    focusDrawer() {
      const drawer = this.$refs.drawer;
      if (drawer && !drawer.contains(document.activeElement)) drawer.focus();
    },

    loadStatus() {
      return axios.get('/api/poll/status')
        .then(response => { this.status = response.data; })
        .catch(error => { this.error = errorText(error); });
    },

    // The poll runs on the server's thread: ask for it, then watch the status until it has served the ticket.
    pollNow() {
      this.waiting = true;
      this.pollMessage = '';
      return axios.post('/api/poll')
        .then(response => this.waitForPoll(response.data.ticket))
        .catch(error => {
          this.waiting = false;
          this.pollMessage = errorText(error);
        });
    },

    // One status check at a time: the next is scheduled when the last one has answered.
    waitForPoll(ticket) {
      if (this.closed) return Promise.resolve();
      let checks = 0;
      return new Promise(resolve => {
        const check = () => {
          checks += 1;
          this.loadStatus().then(() => {
            if (this.closed) return resolve();
            const done = !!this.status && this.status.served >= ticket;
            if (!done && checks < POLL_CHECKS) {
              this.timer = setTimeout(check, POLL_CHECK_MS);
              return;
            }
            this.waiting = false;
            if (!done) this.pollMessage = 'The poll is taking long; reload the details later.';
            else this.load();
            resolve();
          });
        };
        this.timer = setTimeout(check, POLL_CHECK_MS);
      });
    },
  },
};
</script>

<style>
.details-overlay {
  position: fixed;
  inset: 0;
  z-index: var(--p-z-overlay);
  background: var(--p-overlay);
}
.details-drawer {
  position: fixed;
  top: 0;
  right: 0;
  bottom: 0;
  width: min(100vw, 28rem);
  overflow-y: auto;
  overscroll-behavior: contain;
  overflow-wrap: anywhere;
  color: var(--p-text);
  background: var(--p-surface);
  box-shadow: var(--p-shadow-2);
}
.details-drawer .close-details {
  min-width: 3rem;
  min-height: 3rem;
  line-height: 1;
}
.details-drawer .focused-rule {
  border-left: 3px solid var(--p-info);
  padding-left: 0.5rem;
}
</style>
