<template>
  <section class="history-page">
    <div>
      <h1>History</h1>
      <p class="text-muted">The ACL of every router (and the master list) as it was just before each change.</p>
      <div v-if="error" ref="error" tabindex="-1" class="alert alert-danger error">{{ error }}</div>
      <div v-if="done" ref="done" tabindex="-1" class="alert alert-success done">{{ done }}</div>
      <table class="table table-striped history-table table-stack">
        <thead><tr><th>Time</th><th>Change</th><th>Rules</th><th></th></tr></thead>
        <tbody>
          <tr v-for="item in items" :key="item.id" :class="{ 'table-active': viewed && viewed.id === item.id }">
            <td data-label="Time">{{ formatTime(item.time) }}</td>
            <td data-label="Change">{{ item.trigger.summary }}</td>
            <td data-label="Rules">
              <span v-for="(count, name) in item.counts" :key="name" class="me-2 count">{{ name }}: {{ count === null ? 'unreadable' : count }}</span>
              <span class="count master-count">master: {{ item.master === null ? 'none' : item.master }}</span>
            </td>
            <td class="text-nowrap">
              <button class="btn btn-sm btn-secondary me-2 view" :disabled="busy" @click="view(item)">View</button>
              <button class="btn btn-sm btn-warning rollback" :disabled="busy" @click="openRollback(item)">Roll back&hellip;</button>
            </td>
          </tr>
          <tr v-if="!items.length"><td colspan="4" class="text-muted empty">No snapshots yet.</td></tr>
        </tbody>
      </table>
      <div class="d-flex gap-2 mb-3">
        <button class="btn btn-sm btn-secondary prev" :disabled="busy || offset === 0" @click="error = ''; done = ''; load(offset - PAGE)">Newer</button>
        <button class="btn btn-sm btn-secondary next" :disabled="busy || offset + PAGE >= total" @click="error = ''; done = ''; load(offset + PAGE)">Older</button>
        <span class="text-muted align-self-center range">{{ items.length ? offset + 1 : 0 }}&ndash;{{ offset + items.length }} of {{ total }}</span>
      </div>

      <div v-if="viewed" class="viewed mb-4">
        <h4 ref="heading" tabindex="-1">{{ formatTime(viewed.time) }} &mdash; {{ viewed.trigger.summary }}</h4>
        <h5>Compared with now</h5>
        <p v-if="viewed.master === null" class="text-muted no-master">This snapshot has no master list (it predates it).</p>
        <div v-for="entry in viewed.diff.devices" :key="entry.device" class="diff-device mb-2">
          <strong>{{ entry.device }}</strong>
          <span v-if="entry.error || entry.warning" class="text-warning diff-note"> {{ entry.error || entry.warning }}</span>
          <DiffLines v-else :diff="entry" />
        </div>
        <div v-if="viewed.diff.master" class="diff-master mb-2">
          <strong>master list</strong>
          <DiffLines :diff="viewed.diff.master" />
        </div>
        <h5>Rules in the snapshot</h5>
        <div v-for="(rules, name) in viewed.devices" :key="name" class="snapshot-device">
          <details>
            <summary>{{ name }} ({{ Array.isArray(rules) ? rules.length : 'unreadable' }})</summary>
            <ol v-if="Array.isArray(rules)"><li v-for="rule in rules" :key="rule.id">{{ describe(rule) }}</li></ol>
          </details>
        </div>
        <details v-if="viewed.master" class="snapshot-master">
          <summary>master list ({{ viewed.master.rules.length }})</summary>
          <ol><li v-for="rule in viewed.master.rules" :key="rule.id">{{ describe(rule) }}</li></ol>
        </details>
      </div>

      <PlanDialog v-if="plan" :key="plan.preview.state" :preview="plan.preview" :title="plan.title" :notice="plan.notice" :busy="busy" @confirm="confirmPlan" @cancel="plan = null">
        <div class="rollback-options mb-3">
          <div v-for="name in plan.choices" :key="name">
            <label>
              <input type="checkbox" class="pick-device" :value="name" v-model="plan.devices" :disabled="busy || (plan.devices.length === 1 && plan.devices.includes(name))" @change="preparePlan"> {{ name }}
            </label>
          </div>
          <label class="d-block">
            <input type="checkbox" class="restore-master" v-model="plan.restoreMaster" :disabled="busy || !plan.hasMaster" @change="preparePlan"> Restore the master list
            <span v-if="!plan.hasMaster" class="text-muted">(the snapshot has none; the current one is kept, even if a rollback created it)</span>
          </label>
          <ul v-if="plan.preview.warnings.length" class="text-warning warnings">
            <li v-for="w in plan.preview.warnings" :key="`${w.device}|${w.warning}`">{{ w.device || 'master' }}: {{ w.warning }}</li>
          </ul>
          <p class="text-muted mb-0 unmodelled">Only MAC, interface, action, comment, enabled and order are restored. Other rule properties are not.</p>
        </div>
      </PlanDialog>
    </div>
  </section>
</template>

<script>
import axios from 'axios';
import DiffLines from '@/DiffLines.vue';
import PlanDialog from '@/PlanDialog.vue';
import { errorText } from '@/applyError';
import { describe, formatTime } from '@/describeRule';

const PAGE = 50;

export default {
  components: { DiffLines, PlanDialog },
  data() {
    return { PAGE, items: [], total: 0, offset: 0, viewed: null, plan: null, busy: false, error: '', done: '' };
  },
  mounted() {
    return this.load(0);
  },
  methods: {
    describe,
    formatTime,

    load(offset) {
      this.busy = true;
      return axios.get('/api/history', { params: { limit: PAGE, offset } })
        .then(response => {
          this.items = response.data;
          this.total = Number(response.headers['x-total-count']);
          this.offset = offset;
        })
        // a failed reload after a failed apply must not hide which routers were not rolled back
        .catch(error => this.error || this.showError(error))
        .finally(() => { this.busy = false; });
    },

    view(item) {
      this.busy = true;
      this.error = '';
      this.done = '';
      return Promise.all([axios.get(`/api/history/${item.id}`), axios.get(`/api/history/${item.id}/diff`)])
        .then(([snapshot, diff]) => {
          this.viewed = { ...snapshot.data, diff: diff.data };
          return this.$nextTick(() => {
            // the page may have been left while the snapshot loaded
            this.$refs.heading?.scrollIntoView({ block: 'start' });
            this.$refs.heading?.focus({ preventScroll: true });
          });
        })
        .catch(error => this.showError(error))
        .finally(() => { this.busy = false; });
    },

    // the error sits above the table: a failure after a click on a low row would otherwise go unseen.
    // Focus it too: a closing dialog would otherwise refocus its opener and scroll back to the low row
    showError(error) {
      this.error = errorText(error);
      return this.reveal('error');
    },

    reveal(name) {
      return this.$nextTick(() => {
        this.$refs[name]?.scrollIntoView({ block: 'nearest' });
        this.$refs[name]?.focus({ preventScroll: true });
      });
    },

    openRollback(item) {
      this.plan = null;
      // no device list yet: the backend picks the usable ones and the choices come from its preview
      return this.preparePlan(null, {
        id: item.id,
        title: `Roll back to ${formatTime(item.time)}`,
        choices: null,
        devices: null,
        hasMaster: item.master !== null,
        restoreMaster: item.master !== null,
      });
    },

    // the options live outside the preview, so a change of them asks for a new one
    preparePlan(_event, fresh = this.plan) {
      this.busy = true;
      this.error = '';
      this.done = '';
      const { id, title, hasMaster, restoreMaster } = fresh;
      const body = { dry_run: true, restore_master: restoreMaster };
      if (fresh.devices) body.devices = fresh.devices;
      return axios.post(`/api/history/${id}/rollback`, body)
        .then(response => {
          const names = response.data.devices.map(entry => entry.device);
          const choices = fresh.choices || names;
          this.plan = { id, title, choices, devices: fresh.devices || [...names], hasMaster, restoreMaster, preview: response.data };
        })
        .catch(error => {
          // an error behind the open dialog would go unseen
          this.plan = null;
          return this.showError(error);
        })
        .finally(() => { this.busy = false; });
    },

    confirmPlan(accepted) {
      const { id, title, choices, devices, hasMaster, restoreMaster, preview } = this.plan;
      this.busy = true;
      this.error = '';
      return axios.post(`/api/history/${id}/rollback`, {
        devices, restore_master: restoreMaster, confirm: true, state: preview.state, accept_verdict_changes: accepted,
      })
        .then(() => {
          this.plan = null;
          this.viewed = null;
          this.done = 'Rolled back.';
          this.reveal('done');
          return this.load(0);
        })
        .catch(error => {
          const data = error.response && error.response.data;
          if (data && data.preview) {
            this.plan = { id, title, choices, devices, hasMaster, restoreMaster, preview: data.preview, notice: 'The routers changed since the preview; review the new plan.' };
            return;
          }
          this.plan = null;
          this.showError(error);
          return this.load(0);
        })
        .finally(() => { this.busy = false; });
    },
  },
};
</script>

<style scoped>
/* keep a scrolled-to heading, error or message clear of the sticky app header */
.viewed h4, .error, .done {
  scroll-margin-top: 6rem;
}
</style>
