<template>
  <section class="acl-page">
    <h1>ACL</h1>
    <div><MacCheck :refresh="master" @result="onCheckResult" /></div>
    <div v-if="error" class="alert alert-danger">
      <span>{{ error }}</span>
      <button v-if="retry" class="btn btn-secondary btn-sm ms-2 retry" @click="send(retry.url, retry.body, true)">Retry</button>
    </div>
    <div v-if="master && !master.initialised" class="alert alert-info state-uninitialised">
      <p class="mb-2">The master list is not initialised, so there is nothing to compare the routers with.</p>
      <router-link to="/acl/import" class="btn btn-primary btn-sm import-link">Import the master list from the routers</router-link>
      <router-link to="/acl/raw" class="btn btn-secondary btn-sm ms-2 raw-link">Raw per-device view</router-link>
    </div>
    <div v-if="master && master.initialised">
      <div class="d-grid gap-2 d-md-flex mb-2">
        <router-link to="/acl/master/new" class="btn btn-primary btn-sm add-link">Add rule</router-link>
        <button class="btn btn-warning btn-sm reorder" :disabled="busy || !!draft || noRouters" @click="openPlan(PLANS.order)">Reorder (preview)</button>
        <button class="btn btn-warning btn-sm sync" :disabled="busy || !!draft || noRouters" @click="openPlan(PLANS.sync)">Sync to routers (preview)</button>
        <router-link to="/acl/raw" class="btn btn-secondary btn-sm raw-link">Raw per-device view</router-link>
      </div>
      <details class="problems mb-3" open>
        <summary>
          Problems <span :class="['badge', 'problems-count', findings.length ? 'bg-warning text-dark' : 'bg-success']">{{ findings.length }}</span>
        </summary>
        <button v-if="safeCount" class="btn btn-warning btn-sm fix-all my-2" :disabled="busy || !!draft || noRouters" @click="openFixAll">Apply all safe fixes ({{ safeCount }}, preview)</button>
        <p v-if="!findings.length" class="no-problems mt-2">No problems found.</p>
        <div v-for="group in groups" :key="group.type" class="problem-group mt-2" :data-type="group.type">
          <h5>{{ TYPE_TITLES[group.type] }} <span class="badge bg-secondary group-count">{{ group.items.length }}</span></h5>
          <ul class="list-unstyled">
            <li v-for="finding in group.items" :key="finding.id" class="finding mb-1">
              <span class="description">{{ textLabel(finding.description) }}</span>
              <button v-for="option in finding.options" :key="option.id" :class="['btn', 'btn-sm', 'ms-2', 'option', option.id === finding.default ? 'btn-primary' : 'btn-outline-secondary']" :disabled="busy || !!draft || noRouters" @click="openFix(finding, option)">{{ option.label }}</button>
            </li>
          </ul>
        </div>
      </details>
      <!-- the key remounts the dialog per preview, so a tick or review never carries over to a new plan -->
      <PlanDialog v-if="plan" :key="plan.preview.state" :preview="plan.preview" :title="plan.title" :notice="plan.notice" :busy="busy" :rules="master.rules" @confirm="confirmPlan" @cancel="plan = null" />
      <div v-for="(message, device) in master.errors" :key="device" class="alert alert-warning device-error">
        {{ device }}: {{ message }}
      </div>
      <div v-if="moved.size" class="alert alert-warning unsaved d-flex align-items-center gap-2">
        <span class="unsaved-text">Unsaved order ({{ moved.size }} rules moved)</span>
        <button class="btn btn-warning btn-sm apply-order ms-auto" :disabled="busy || noRouters" @click="applyOrder">Apply order (preview)</button>
        <button class="btn btn-secondary btn-sm discard-order" :disabled="busy" @click="draft = null">Discard</button>
      </div>
      <span id="grip-hint" class="visually-hidden">Arrow up or down moves the rule</span>
      <span class="visually-hidden announce" aria-live="polite">{{ announcement }}</span>
      <div class="table-responsive" tabindex="0" role="region" aria-label="Master rules" @focusin="revealFocus">
        <table class="table table-sm w-100 master-table">
          <thead>
            <tr>
              <th class="grip-col"></th>
              <th class="rule-col">Rule</th>
              <th v-for="column in columns" :key="column" class="iface-col">{{ label(column) }}</th>
              <th></th>
              <th v-for="device in master.devices" :key="device">
                {{ device }}
                <span v-if="master.order_drift[device]" class="badge bg-warning text-dark order-drift">order differs</span>
              </th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(rule, i) in rows" :key="rule.id" :data-id="rule.id" :class="rowClasses(rule, i)">
              <td class="grip-col">
                <button type="button" class="btn btn-sm grip" :aria-label="'Move ' + describe(rule)" aria-describedby="grip-hint" @pointerdown="startDrag($event, rule)" @keydown.up.prevent="nudge(rule, -1)" @keydown.down.prevent="nudge(rule, 1)">⋮⋮</button>
              </td>
              <td class="rule-col">
                <div class="rule-name">{{ rule.comment }}</div>
                <small class="rule-sub">#{{ i }} · {{ rule.mac || 'any MAC' }}</small>
              </td>
              <td v-for="column in columns" :key="column" :class="cellClasses(hier[i].cells[column])" :title="cellTitle(rule, hier[i].cells[column], column)">
                <span v-if="hier[i].cells[column].state !== 'none'" role="img" :aria-label="cellTitle(rule, hier[i].cells[column], column)">{{ GLYPHS[rule.action] }}</span>
              </td>
              <td>
                <button :class="rule.disabled ? 'btn btn-outline-secondary btn-sm toggle' : 'btn btn-success btn-sm toggle'"
                        :disabled="busy" @click="toggle(rule)">
                  {{ rule.disabled ? 'Disabled' : 'Enabled' }}
                </button>
              </td>
              <td v-for="device in master.devices" :key="device">
                <span :class="['badge', 'status', { twin: stateOf(rule, device).state === 'twin' }, stateBadge(stateOf(rule, device))]" :title="stateOf(rule, device).fields ? stateOf(rule, device).fields.join(', ') : ''">
                  {{ shortStateText(stateOf(rule, device), numbers[stateOf(rule, device).of]) }}<template v-if="stateOf(rule, device).fields"> ({{ stateOf(rule, device).fields.join(', ') }})</template>
                </span>
                <small v-if="stateOf(rule, device).last_used !== undefined" class="last-used d-block text-muted">{{ lastUsedText(stateOf(rule, device)) }}</small>
              </td>
              <td>
                <div class="d-flex gap-2">
                  <button class="btn btn-secondary btn-sm details-button" @click="details = { ruleId: rule.id }">Details</button>
                  <router-link :to="{ name: 'EditMasterRule', params: { id: rule.id } }" class="btn btn-primary btn-sm">Edit</router-link>
                  <button class="btn btn-danger btn-sm remove" :disabled="busy" @click="remove(rule)">Delete</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="legend small mt-1">
        <span class="legend-cell cell-accept">✓</span> <span class="legend-cell cell-reject">✕</span> the rule decides there ·
        <span class="legend-cell shade-reject">&nbsp;</span> decided above by a catch-all ·
        <span class="legend-cell cell-unreachable">✕</span> never reached ·
        <span class="legend-cell cell-disabled">✕</span> disabled
      </p>
      <p class="last-used-note small text-muted mt-1">Last used comes from each router's log and rule counters, so older use may not show.</p>
      <h4 class="mt-4">Not in master</h4>
      <p v-if="!extras.length" class="no-extra">No router has rules that are missing from the master list.</p>
      <div v-else class="table-responsive" @focusin="revealFocus">
        <table class="table table-striped table-sm w-100 extra-table table-stack">
          <thead>
            <tr><th>Device</th><th>#</th><th>Comment</th><th>MAC Addr.</th><th>Interface</th><th>Action</th><th>State</th><th></th></tr>
          </thead>
          <tbody>
            <tr v-for="rule in extras" :key="rule.device + rule.id">
              <td data-label="Device">{{ rule.device }}</td>
              <td data-label="#">{{ rule.number }}</td>
              <td data-label="Comment">{{ rule.comment }}</td>
              <td data-label="MAC">{{ rule.mac }}</td>
              <td data-label="Interface">{{ rule.interface }}</td>
              <td data-label="Action">{{ rule.action }}</td>
              <td data-label="State">{{ rule.disabled ? 'disabled' : 'enabled' }}</td>
              <td>
                <button v-if="rule.mac" class="btn btn-secondary btn-sm me-2 extra-details" @click="details = { mac: rule.mac }">Details</button>
                <template v-if="extraFinding(rule)">
                  <button v-for="option in extraFinding(rule).options" :key="option.id" :class="['btn', 'btn-sm', 'me-2', 'extra-option', option.id === 'adopt' ? 'btn-primary' : 'btn-danger']" :disabled="busy || !!draft" @click="openFix(extraFinding(rule), option)">{{ option.id === 'adopt' ? 'Adopt' : 'Delete from router' }}</button>
                </template>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
    <RuleDetails v-if="details" :rule-id="details.ruleId" :mac="details.mac" @close="details = null" />
  </section>
</template>

<script>
import axios from 'axios';
import io from 'socket.io-client';
import MacCheck from '@/MacCheck.vue';
import PlanDialog from '@/PlanDialog.vue';
import RuleDetails from '@/RuleDetails.vue';
import { errorText, failedDevices } from '@/applyError';
import { describe, lastUsedText, shortStateText, stateBadge } from '@/describeRule';
import { ifaceLabel, noteDevices, textLabel } from '@/networks';
import { hierarchy, interfaces } from '@/hierarchy';

const PLANS = {
  order: { url: '/api/master/order', title: 'Reorder the master list and the routers' },
  sync: { url: '/api/master/sync', title: 'Sync the routers to the master list' },
};

const GLYPHS = { accept: '\u2713', reject: '\u2715' };
const SCROLL_EDGE = 48; // px from the window edge where a drag starts to scroll
const SCROLL_STEP = 16; // px per pointer move

const sameList = (a, b) => a.length === b.length && a.every((x, i) => x === b[i]);

const FIX_URL = '/api/master/fix';
const FIX_ALL = { url: '/api/master/fix-all', title: 'Apply all safe fixes' };
const TYPE_TITLES = {
  missing_on_device: 'Missing on a router',
  extra_on_device: 'Not in the master list',
  differs: 'Differs from the master list',
  action_differs: 'Other action on a router',
  duplicate_on_device: 'Duplicate on a router',
  order_drift: 'Other order on a router',
  shadowed: 'Never used (shadowed)',
  redundant: 'Changes no verdict (redundant)',
  contradiction: 'Contradicting rules',
};

export default {
  components: { MacCheck, PlanDialog, RuleDetails },
  data() {
    return {
      stateBadge,
      shortStateText,
      lastUsedText,
      GLYPHS,
      PLANS,
      TYPE_TITLES,
      plan: null,
      describe,
      textLabel,
      details: null,
      draft: null,
      dragging: null,
      pointerId: null,
      announcement: '',
      findings: [],
      safeCount: 0,
      master: null,
      matched: new Set(),
      busy: false,
      error: '',
      retry: null,
      socket: null,
    };
  },
  computed: {
    // every plan needs a router to write to
    noRouters() {
      return !this.master.devices.length;
    },
    extras() {
      return Object.values(this.master.extra).flat();
    },
    rows() {
      if (!this.draft) return this.master.rules;
      const byId = Object.fromEntries(this.master.rules.map(r => [r.id, r]));
      return this.draft.map(id => byId[id]);
    },
    // the "#" each row shows, which follows an unsaved order
    numbers() {
      return Object.fromEntries(this.rows.map((rule, i) => [rule.id, i]));
    },
    moved() {
      if (!this.draft) return new Set();
      return new Set(this.draft.filter((id, i) => id !== this.master.rules[i].id));
    },
    columns() {
      const named = interfaces([...this.master.rules, ...this.extras]);
      return named.length ? named : [''];
    },
    hier() {
      return hierarchy(this.rows, this.columns);
    },
    groups() {
      return Object.keys(TYPE_TITLES)
        .map(type => ({ type, items: this.findings.filter(f => f.type === type) }))
        .filter(group => group.items.length);
    },
  },
  mounted() {
    axios.get('/api/master')
      .then(response => { this.setMaster(response.data); })
      .catch(error => { this.error = errorText(error); });
    this.loadFindings();
    this.socket = io();
    this.socket.on('master_update', (data) => {
      noteDevices(data.devices);
      this.setMaster(data);
      this.loadFindings();
    });
  },
  beforeUnmount() {
    this.stopDrag();
    this.socket.disconnect();
  },
  methods: {
    setMaster(data) {
      this.master = data;
      const present = new Set(data.rules.map(rule => 'master|' + rule.id));
      this.matched = new Set([...this.matched].filter(key => present.has(key)));
      if (!this.draft) return;
      const ids = data.rules.map(rule => rule.id);
      if (sameList(ids, this.draft)) {
        this.stopDrag();
        this.draft = null;
      } else if (!sameList([...ids].sort(), [...this.draft].sort())) {
        this.stopDrag();
        this.draft = null;
        this.error = 'The master list changed; the unsaved order was discarded.';
      }
    },

    label(column) {
      return ifaceLabel(column) || 'any';
    },

    // a draft that equals the saved order is no unsaved order
    settleDraft() {
      if (sameList(this.draft, this.master.rules.map(rule => rule.id))) this.draft = null;
    },

    startDrag(event, rule) {
      if (event.button !== 0 || this.busy || this.plan) return;
      event.preventDefault();
      this.draft = this.draft || this.master.rules.map(r => r.id);
      this.dragging = rule.id;
      this.pointerId = event.pointerId;
      window.addEventListener('pointermove', this.dragMove);
      window.addEventListener('pointerup', this.endDrag);
      window.addEventListener('pointercancel', this.endDrag);
    },

    dragMove(event) {
      if (event.pointerId !== this.pointerId) return;
      const others = [...this.$el.querySelectorAll('.master-table tbody tr[data-id]')].filter(tr => tr.dataset.id !== this.dragging);
      const target = others.filter(tr => {
        const box = tr.getBoundingClientRect();
        return box.top + box.height / 2 < event.clientY;
      }).length;
      this.place(this.dragging, target);
      if (event.clientY < SCROLL_EDGE) window.scrollBy(0, -SCROLL_STEP);
      if (event.clientY > window.innerHeight - SCROLL_EDGE) window.scrollBy(0, SCROLL_STEP);
    },

    endDrag(event) {
      if (event.pointerId !== this.pointerId) return;
      this.stopDrag();
      this.settleDraft();
    },

    stopDrag() {
      this.dragging = null;
      window.removeEventListener('pointermove', this.dragMove);
      window.removeEventListener('pointerup', this.endDrag);
      window.removeEventListener('pointercancel', this.endDrag);
    },

    place(id, target) {
      const next = this.draft.filter(x => x !== id);
      next.splice(target, 0, id);
      if (!sameList(next, this.draft)) this.draft = next;
    },

    // Chrome leaves a partly visible focused control where it is, under the sticky columns or past the edge; scroll-padding on the master table's container then positions it
    // The grip sits in a sticky column: it never leaves the view, and scrolling for it would jump the table
    revealFocus(event) {
      if (event.target.closest('.grip-col')) return;
      event.target.scrollIntoView({ inline: 'nearest', block: 'nearest' });
    },

    nudge(rule, step) {
      if (this.busy || this.plan) return;
      const order = this.draft || this.master.rules.map(r => r.id);
      const to = order.indexOf(rule.id) + step;
      if (to < 0 || to >= order.length) return;
      this.draft = order;
      this.place(rule.id, to);
      this.settleDraft();
      this.announcement = `Moved to position ${to + 1} of ${order.length}`;
      this.$nextTick(() => {
        this.$el.querySelector(`tr[data-id="${rule.id}"] .grip`).focus();
      });
    },

    applyOrder() {
      return this.openPlan({ url: PLANS.order.url, title: 'Apply the new order' }, { order: this.draft });
    },

    loadFindings() {
      return axios.get('/api/master/inconsistencies')
        .then(response => {
          this.findings = response.data.findings;
          this.safeCount = response.data.safe;
        })
        .catch(error => { this.error = errorText(error); });
    },

    extraFinding(rule) {
      return this.findings.find(f => f.type === 'extra_on_device' && f.device === rule.device && f.rule.id === rule.id);
    },

    stateOf(rule, device) {
      return this.master.status[rule.id][device];
    },

    rowClasses(rule, i) {
      const h = this.hier[i];
      return {
        'acl-match': this.isMatch(rule),
        'catchall-row': h.catchall,
        ['catchall-' + rule.action]: h.catchall,
        'row-unreachable': h.unreachable,
        'row-moved': this.moved.has(rule.id),
        dragging: this.dragging === rule.id,
      };
    },

    cellClasses(cell) {
      return ['iface-cell', 'cell-' + cell.state, cell.shade ? 'shade-' + cell.shade.action : ''];
    },

    cellTitle(rule, cell, column) {
      if (cell.state === 'none') return '';
      if (cell.state === 'disabled') return `disabled ${rule.action} on ${this.label(column)}`;
      if (cell.state === 'unreachable') return `decided earlier by ${describe(this.rows.find(r => r.id === cell.by))}`;
      return `${rule.action} on ${this.label(column)}`;
    },

    isMatch(rule) {
      return this.matched.has('master|' + rule.id);
    },

    onCheckResult(results) {
      this.matched = new Set(
        results.filter(r => r.rule).map(r => r.device + '|' + r.rule.id)
      );
      this.$nextTick(() => {
        const row = this.$el.querySelector('.acl-match');
        if (row) row.scrollIntoView({ block: 'center' });
      });
    },

    send(url, body, retryable = false, removal = false) {
      this.busy = true;
      this.error = '';
      this.retry = null;
      return axios.post(url, body)
        .catch(error => {
          console.error(error);
          this.error = errorText(error, '', removal);
          if (retryable && failedDevices(error).length) this.retry = { url, body };
        })
        .finally(() => { this.busy = false; });
    },

    openFix(finding, option) {
      return this.openPlan({ url: FIX_URL, title: option.label }, { finding_id: finding.id, option: option.id });
    },

    openFixAll() {
      return this.openPlan(FIX_ALL);
    },

    // `body` names what to fix (a finding and its option); it is sent again on confirm
    openPlan(kind, body = {}) {
      this.busy = true;
      this.error = '';
      return axios.post(kind.url, { ...body, dry_run: true })
        .then(response => { this.plan = { ...kind, body, preview: response.data }; })
        .catch(error => { this.error = this.explain(error); })
        .finally(() => { this.busy = false; });
    },

    confirmPlan(accepted) {
      const { url, title, body, preview } = this.plan;
      this.busy = true;
      this.error = '';
      return axios.post(url, { ...body, confirm: true, state: preview.state, accept_verdict_changes: accepted })
        .then(() => { this.plan = null; })
        .catch(error => {
          console.error(error);
          const data = error.response && error.response.data;
          if (data && data.preview) {
            this.plan = { url, title, body, preview: data.preview, notice: 'The routers changed since the preview; review the new plan.' };
            return;
          }
          this.plan = null;
          const failed = failedDevices(error);
          if (failed.length && url !== PLANS.order.url) {
            this.error = 'Not applied on: ' + failed.map(r => `${r.device} (${r.error || 'not verified'})`).join(', ') + '.';
          } else {
            this.error = this.explain(error);
          }
        })
        .finally(() => { this.busy = false; });
    },

    // a fix for a problem that is gone is a 409 without a preview
    explain(error) {
      const data = error.response && error.response.data;
      if (data && data.error === 'stale finding') {
        this.loadFindings();
        return 'That problem has changed; the list was reloaded.';
      }
      return errorText(error);
    },

    toggle(rule) {
      return this.send(rule.disabled ? '/api/master/rule/enable' : '/api/master/rule/disable', { id: rule.id }, true);
    },

    remove(rule) {
      if (!window.confirm(`Delete ${rule.mac || 'any MAC'} on ${ifaceLabel(rule.interface) || 'any interface'} (${rule.action}) from the master list and all routers?`)) return;
      return this.send('/api/master/rule/delete', { id: rule.id }, false, true);
    },
  },
};
</script>

<style>
.master-table th,
.master-table td,
.extra-table th,
.extra-table td {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
/* one source for the sticky block's width: the columns and the keyboard scroll padding both read it */
.acl-page {
  --acl-grip-w: 2.5rem;
  --acl-rule-w: 15rem;
}
@media (max-width: 576px) {
  .acl-page {
    --acl-rule-w: 11rem;
  }
}
.master-table .grip-col,
.master-table .rule-col {
  position: sticky;
  left: 0;
  z-index: var(--p-z-sticky-col);
}
.master-table .grip-col {
  width: var(--acl-grip-w);
  min-width: var(--acl-grip-w);
  max-width: var(--acl-grip-w);
}
.master-table .rule-col {
  left: var(--acl-grip-w);
  width: var(--acl-rule-w);
  min-width: var(--acl-rule-w);
  max-width: var(--acl-rule-w);
}
.master-table .rule-name {
  max-width: 14rem;
}
@media (max-width: 576px) {
  .master-table .rule-name {
    max-width: 8rem;
  }
  /* fits beside the sticky columns of a 375px phone */
  .master-table .status.twin {
    max-width: 7.5rem;
    text-align: left;
    white-space: normal;
  }
}
.master-table .grip {
  touch-action: none;
  cursor: grab;
  color: inherit;
  border: 0;
  padding: 0 0.25rem;
  min-width: 2rem;
  min-height: 2rem;
}
/* keyboard focus must not scroll a control under the sticky columns (left) or against the edge, where its ring is clipped (right) */
.table-responsive:has(> .master-table) {
  scroll-padding-inline: calc(var(--acl-grip-w) + var(--acl-rule-w)) var(--p-space-2);
}
/* cells clip overflow for the text ellipsis; a button's focus ring (outside it) must not be clipped */
.master-table td:has(.btn:not(.grip)),
.extra-table td:has(.btn) {
  overflow: visible;
}
/* the grip's cell is narrow, so its ring sits inside the button */
.master-table .grip:focus-visible {
  outline-offset: -2px;
}
.row-moved > td:first-child {
  border-left: 4px solid var(--p-warning);
}
.dragging {
  outline: 3px dashed var(--p-warning);
  outline-offset: -3px;
}
.rule-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.rule-name {
  font-weight: bold;
}
.iface-cell {
  text-align: center;
}
.shade-accept {
  --bs-table-bg: var(--acl-shade-accept);
}
.shade-reject {
  --bs-table-bg: var(--acl-shade-reject);
}
.cell-accept {
  --bs-table-bg: var(--acl-accept);
  --bs-table-color: var(--acl-on);
}
.cell-reject {
  --bs-table-bg: var(--acl-reject);
  --bs-table-color: var(--acl-on);
}
/* a shaded cell with no rule of its own says so in text as well as in colour (grayscale, colour blindness) */
.iface-cell.cell-none:is(.shade-accept, .shade-reject)::before {
  content: '\2013' / '';
  color: var(--p-muted);
}
.cell-disabled {
  background-image: repeating-linear-gradient(45deg, transparent 0 4px, var(--acl-hatch) 4px 8px);
}
.cell-unreachable {
  text-decoration: line-through;
  --bs-table-color: var(--acl-unreachable);
  color: var(--acl-unreachable);
}
.row-unreachable .rule-name {
  text-decoration: line-through;
  color: var(--acl-unreachable);
}
.catchall-row {
  font-weight: bold;
}
.catchall-row > td {
  border-top: 3px solid transparent;
}
.catchall-accept > td {
  border-top-color: var(--p-success);
}
.catchall-reject > td {
  border-top-color: var(--p-danger);
}
.legend-cell {
  display: inline-block;
  min-width: 1.5rem;
  text-align: center;
  color: var(--p-text);
  background-color: var(--p-surface);
}
.legend-cell.cell-accept {
  color: var(--acl-on);
  background: var(--acl-accept);
}
.legend-cell.cell-reject {
  color: var(--acl-on);
  background: var(--acl-reject);
}
.legend-cell.shade-reject {
  background: var(--acl-shade-reject);
}
.legend-cell.cell-unreachable {
  background: var(--acl-shade-reject);
  color: var(--acl-unreachable);
}
</style>
