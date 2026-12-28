<template>
  <div class="plan-overlay">
    <div ref="dialog" class="plan-dialog p-3" tabindex="-1" role="dialog" aria-modal="true" aria-labelledby="plan-title">
      <h4 id="plan-title" class="plan-title">{{ title }}</h4>
      <slot />
      <div v-if="notice" class="alert alert-warning notice">
        <p class="mb-2">{{ notice }}</p>
        <label class="d-block">
          <input type="checkbox" class="reviewed" v-model="reviewed"> I have reviewed the new plan
        </label>
      </div>
      <div v-if="rows.length" class="alert alert-danger verdict-changes">
        <strong>These verdicts change:</strong>
        <table class="table table-sm table-borderless mb-0 table-stack">
          <thead><tr><th>MAC</th><th>Interface</th><th>Where: change</th></tr></thead>
          <tbody>
            <tr v-for="row in rows" :key="row.key" class="verdict-change">
              <td data-label="MAC">{{ row.mac || 'any other MAC' }}</td>
              <td data-label="Interface">{{ ifaceLabel(row.interface) || 'other interfaces' }}</td>
              <td data-label="Change">
                <div v-for="item in row.items" :key="item.who" class="verdict-item">
                  {{ item.who }}: {{ item.old.verdict }} &rarr; {{ item.new.verdict }}
                  ({{ describe(item.old.rule) }} &rarr; {{ describe(item.new.rule) }})
                </div>
              </td>
            </tr>
          </tbody>
        </table>
        <label class="mt-2 d-block">
          <input type="checkbox" class="accept" v-model="accepted"> I accept these verdict changes
        </label>
      </div>
      <ul v-if="preview.master_changes.length" class="master-changes">
        <li v-for="change in preview.master_changes" :key="change">{{ textLabel(change) }}</li>
      </ul>
      <ol v-if="preview.moves && preview.moves.length" class="master-moves">
        <li v-for="move in preview.moves" :key="move.id">move {{ label(move.id) }} before {{ label(move.before) }}</li>
      </ol>
      <p v-if="failing" class="text-warning device-skip mb-2">A router with an error is skipped; changes to the master list are still saved.</p>
      <div v-for="entry in preview.devices" :key="entry.device" class="plan-device mb-2">
        <strong>{{ entry.device }}</strong>
        <span v-if="entry.error" class="text-danger device-error"> {{ entry.error }}</span>
        <span v-else-if="!entry.ops.length" class="text-muted no-ops"> no changes</span>
        <details v-else>
          <summary>{{ entry.ops.length }} commands</summary>
          <pre class="commands mb-0">{{ entry.ops.map(op => op.cmd).join('\n') }}</pre>
        </details>
      </div>
      <div class="d-flex gap-2 mt-2">
        <button class="btn btn-primary confirm" :disabled="busy || blocked" @click="$emit('confirm', accepted)">{{ confirmLabel }}</button>
        <button class="btn btn-secondary cancel" :disabled="held" @click="$emit('cancel')">Cancel</button>
      </div>
    </div>
  </div>
</template>

<script>
import { describe } from '@/describeRule';
import { ifaceLabel, textLabel } from '@/networks';

import { lastOpener, restoreFocus, keepFocusInside } from '@/dialogFocus';

export default {
  props: {
    preview: { type: Object, required: true },
    title: { type: String, required: true },
    notice: { type: String, default: '' },
    busy: { type: Boolean, default: false },
    rules: { type: Array, default: () => [] },
    confirmLabel: { type: String, default: 'Confirm' },
    // the request cannot be called off: no Cancel or Escape while busy
    holdWhileBusy: { type: Boolean, default: false },
  },
  emits: ['confirm', 'cancel'],
  data() {
    return { accepted: false, reviewed: false };
  },
  computed: {
    failing() {
      return this.preview.devices.some(entry => entry.error);
    },
    rows() {
      const rows = new Map();
      const add = (who, change) => {
        const key = `${change.mac}|${change.interface}`;
        if (!rows.has(key)) rows.set(key, { key, mac: change.mac, interface: change.interface, items: [] });
        const items = rows.get(key).items;
        const same = items.find(i => this.describe(i.old.rule) === this.describe(change.old.rule) && this.describe(i.new.rule) === this.describe(change.new.rule)
          && i.old.verdict === change.old.verdict && i.new.verdict === change.new.verdict);
        if (same) same.who += `, ${who}`;
        else items.push({ who, old: change.old, new: change.new });
      };
      this.preview.verdict_changes.forEach(change => add('master', change));
      this.preview.devices.forEach(entry => (entry.verdict_changes || []).forEach(change => add(entry.device, change)));
      return [...rows.values()];
    },
    held() {
      return this.holdWhileBusy && this.busy;
    },
    blocked() {
      return (this.rows.length > 0 && !this.accepted) || (this.notice !== '' && !this.reviewed);
    },
  },
  watch: {
    // both buttons are disabled now: keep the focus in the dialog
    held(value) {
      if (value) this.$refs.dialog.focus();
    },
  },
  mounted() {
    this.opener = lastOpener();
    this.$refs.dialog.focus();
    window.addEventListener('keydown', this.onKey);
  },
  beforeUnmount() {
    window.removeEventListener('keydown', this.onKey);
    restoreFocus(this.opener);
  },
  methods: {
    onKey(event) {
      if (event.key === 'Escape' && !this.held) this.$emit('cancel');
      if (event.key === 'Tab') keepFocusInside(event, this.$refs.dialog);
    },
    ifaceLabel,
    textLabel,
    describe(rule) {
      return rule ? describe(rule) : 'no rule';
    },
    label(id) {
      const rule = this.rules.find(r => r.id === id);
      return rule ? describe(rule) : id;
    },
  },
};
</script>

<style>
.plan-overlay {
  position: fixed;
  inset: 0;
  z-index: var(--p-z-overlay);
  background: var(--p-overlay);
  overflow-y: auto;
  padding: 4rem 1rem;
}
.plan-dialog {
  max-width: 60rem;
  margin: 0 auto;
  color: var(--p-text);
  background: var(--p-surface);
  border-radius: var(--p-radius-lg);
  box-shadow: var(--p-shadow-2);
}
.plan-dialog .commands {
  color: var(--p-muted);
  white-space: pre-wrap;
}
</style>
