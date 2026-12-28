<template>
  <section class="candidates-page">
    <div class="d-flex justify-content-between align-items-center mb-2">
      <h1 class="mb-0">Wifi candidates</h1>
      <button @click="RefreshCandidates"
              :disabled="isRefreshing"
              class="btn btn-primary btn-sm">
              Refresh
      </button>
    </div>
    <div v-if="error" class="alert alert-danger" role="alert">{{ error }}</div>
    <div v-if="masterInitialised === false" class="alert alert-info import-hint">
      The master list is not initialised, so Allow and Reject change the routers directly.
      <router-link to="/acl/import">Import the master list</router-link>
    </div>
    <table class="table table-striped table-sm w-100 table-stack">
      <thead>
        <tr>
          <th>MAC Addr.</th>
          <th>Interface</th>
          <th>Timestamp</th>
          <th>About</th>
          <th>Comment</th>
          <th>Action</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="candidate in candidates" :key="candidate.mac">
          <td data-label="MAC"><button type="button" class="btn btn-link p-0 clickable" @click="details = { mac: candidate.mac }">{{ candidate.mac }}</button></td>
          <td data-label="Interface">
            {{ candidate.interface }}
            <div v-if="candidate.insights.chip"><span :class="candidate.insights.chip.cls">{{ candidate.insights.chip.text }}</span></div>
          </td>
          <td data-label="Seen">{{ candidate.timestamp }}</td>
          <td data-label="About" class="cand-about">
            <div v-if="candidate.insights.device" class="cand-device">
              <!-- chip, text and note share a line: Vue drops whitespace that contains a newline between elements -->
              <span v-if="candidate.insights.device.chip" :class="candidate.insights.device.chip.cls">{{ candidate.insights.device.chip.text }}</span> <strong v-if="candidate.insights.device.vendor">{{ candidate.insights.device.vendor }}</strong><span v-else class="text-muted">{{ candidate.insights.device.note }}</span>
              <template v-if="candidate.insights.device.rest"> &middot; {{ candidate.insights.device.rest }}</template>
            </div>
            <div v-if="candidate.insights.history" class="cand-history">
              <span v-if="candidate.insights.history.chip" :class="candidate.insights.history.chip.cls">{{ candidate.insights.history.chip.text }}</span> <span :class="{ 'text-muted': candidate.insights.history.muted }">{{ candidate.insights.history.text }}</span>
              <template v-if="candidate.insights.history.decision"> &middot; <span :class="candidate.insights.history.decision.cls">{{ candidate.insights.history.decision.text }}</span></template>
            </div>
            <div v-if="candidate.insights.lease" :class="['cand-lease', { 'text-muted': candidate.insights.lease.muted }]">{{ candidate.insights.lease.text }}</div>
          </td>
          <td data-label="Comment">
            <input type="text" aria-label="Comment" v-model="candidate.comment" class="form-control form-control-sm" />
          </td>
          <td>
            <div class="d-grid gap-2 d-md-flex">
              <button class="btn btn-danger btn-sm"
                      :disabled="candidate.isProcessing || !candidate.comment"
                      @click="reject(candidate)">
                Reject
              </button>
              <button class="btn btn-success btn-sm"
                      :disabled="candidate.isProcessing || !candidate.comment"
                      @click="allow(candidate)">
                Allow
              </button>
            </div>
          </td>
        </tr>
      </tbody>
    </table>
    <RuleDetails v-if="details" :mac="details.mac" @close="details = null" />
  </section>
</template>

<script>
import axios from 'axios';
import io from 'socket.io-client';
import RuleDetails from '@/RuleDetails.vue';
import { deviceLine, historyLine, leaseLine, networkChip } from '@/insights';
import { ERRORS, noteDevices, textLabel } from '@/networks';

const RESULT_LABELS = {
  conflict: 'conflicting rule exists',
  skipped: 'not changed',
  exists: 'already present',
  enable: 'existing rule enabled',
  move: 'existing rule moved before the blocking rule',
  move_enable: 'existing rule moved and enabled',
  add: 'rule added',
};

export default {
  components: { RuleDetails },
  data() {
    return {
      candidates: [],
      details: null,
      isRefreshing: false,
      error: '',
      masterInitialised: null,
      socket: null,
    };
  },
  mounted() {
    axios.get('/api/candidates')
      .then(response => {
        this.setCandidates(response.data);
      })
      .catch(error => {
        console.error(error);
      });
    axios.get('/api/master')
      .then(response => {
        noteDevices(response.data.devices);
        this.masterInitialised = response.data.initialised;
      })
      .catch(error => {
        console.error(error);
      });
    this.socket = io();
    this.socket.on('master_update', (data) => {
      noteDevices(data.devices);
      // a router is back: the refusal for having none is over
      if (data.devices?.length && this.error === ERRORS.no_devices) this.error = '';
      this.masterInitialised = data.initialised;
    });
    this.socket.on('connect', () => {
      console.log('Connected to WebSocket server');
    });
    this.socket.on('candidates_update', (data) => {
      this.setCandidates(data);
    });
  },
  beforeUnmount() {
    this.socket.disconnect();
  },
  methods: {
    setCandidates(data) {
      const comments = {};
      this.candidates.forEach(c => { comments[c.mac] = c.comment; });
      this.candidates = data.map(candidate => ({
        ...candidate,
        isProcessing: false,
        insights: {
          chip: networkChip(candidate),
          device: deviceLine(candidate),
          history: historyLine(candidate),
          lease: leaseLine(candidate),
        },
        comment: comments[candidate.mac] || '',
      }));
    },
    RefreshCandidates() {
      this.isRefreshing = true;
      this.error = '';
      axios.get('/api/candidates/refresh')
        .then(response => {
          this.setCandidates(response.data);
        })
        .catch(error => {
          console.error(error);
          this.error = this.errorText(error);
        })
        .finally(() => {
          this.isRefreshing = false;
        });
    },
    errorText(error) {
      const data = error.response && error.response.data;
      if (!data) {
        return error.message;
      }
      const message = data.error ? ERRORS[data.error] || textLabel(data.error) : error.message;
      const failed = (data.results || [])
        .map(r => `${r.device}: ${r.error || RESULT_LABELS[r.result] || r.result}${r.verified === false ? ' (not verified)' : ''}`)
        .join('; ');
      return failed ? `${message} (${failed})` : message;
    },
    send(candidate, action) {
      candidate.isProcessing = true;
      this.error = '';
      axios.post(`/api/candidate/${action}`, { mac: candidate.mac, comment: candidate.comment })
        .catch(error => {
          console.error(error);
          this.error = this.errorText(error);
        })
        .finally(() => {
          candidate.isProcessing = false;
        });
    },
    reject(candidate) {
      this.send(candidate, 'reject');
    },
    allow(candidate) {
      this.send(candidate, 'allow');
    },
  },
};
</script>

<style>
/* the MAC is the whole cell's tap target */
.candidates-page td > .clickable {
  display: block;
  width: 100%;
  font-size: inherit;
  min-height: var(--p-target);
  text-align: left;
}
/* a long vendor or hostname wraps inside the cell */
.candidates-page .cand-about {
  max-width: 26rem;
  overflow-wrap: anywhere;
}
.candidates-page .cand-about > div + div {
  margin-top: var(--p-space-1);
}
/* Reject and Allow share the card's action line */
@media (max-width: 576px) {
  .candidates-page .d-grid {
    grid-template-columns: 1fr 1fr;
  }
  /* the 44px MAC button centres its text: give the caption the same line height so both sit on one line */
  .candidates-page td[data-label='MAC']::before {
    line-height: var(--p-target);
  }
  /* an old payload has no insights: no caption for an empty About cell */
  .candidates-page .cand-about:empty::before {
    display: none;
  }
}
</style>
