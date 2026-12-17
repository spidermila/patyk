<template>
  <form class="mac-check text-start my-3" @submit.prevent="check">
    <div class="input-group">
      <input v-model="mac" type="text" class="form-control mac-input" placeholder="Paste a MAC address" aria-label="MAC address">
      <select v-model="interface" class="form-select iface-select" aria-label="Interface">
        <option value="">(unspecified)</option>
        <option v-for="name in interfaces" :key="name" :value="name">{{ ifaceLabel(name) }}</option>
      </select>
      <button type="submit" class="btn btn-primary">Check</button>
    </div>
    <div v-if="error" class="alert alert-danger mt-2 mb-0">{{ error }}</div>
    <ul class="list-unstyled mt-2 mb-0">
      <li v-for="r in results" :key="r.device" class="check-result">
        <strong>{{ r.device }}</strong>
        <span v-if="r.error" class="badge bg-warning text-dark ms-2">{{ r.error }}</span>
        <template v-else>
          <span :class="['badge', 'ms-2', badge(r.verdict)]">{{ label(r) }}</span>
          <span v-if="r.rule" class="ms-2 matched-rule">
            #{{ r.rule.number }} {{ r.rule.mac || 'any MAC' }} {{ ifaceLabel(r.rule.interface) || 'any interface' }}
            {{ r.rule.action }} {{ r.rule.comment }}
          </span>
          <span v-if="differsFromMaster(r)" class="ms-2 text-warning differs">device differs from master</span>
        </template>
      </li>
    </ul>
  </form>
</template>

<script>
import axios from 'axios';
import { ifaceLabel } from '@/networks';

// accept and default-accept both let the client in
const effective = (verdict) => (verdict === 'reject' ? 'reject' : 'accept');
const BADGES = { accept: 'bg-success', reject: 'bg-danger' };

export default {
  name: 'MacCheck',
  emits: ['result'],
  props: {
    // Changes whenever the ACL changes; shown results are then re-checked.
    refresh: { default: null },
  },
  data() {
    return { mac: '', interface: '', interfaces: [], results: [], error: '' };
  },
  watch: {
    interface() {
      this.clear();
    },
    refresh() {
      if (this.checked) this.send(this.checked);
    },
    mac(value) {
      if (value === '') this.clear();
    },
  },
  created() {
    this.latest = 0; // id of the newest request; older responses are ignored
    this.checked = null; // {mac, interface} last submitted; re-posted on refresh
  },
  mounted() {
    axios.get('/api/acl/interfaces')
      .then(response => { this.interfaces = response.data; })
      .catch(error => { console.error(error); });
  },
  methods: {
    ifaceLabel,
    setResults(results) {
      this.results = results;
      this.$emit('result', results);
    },
    differsFromMaster(result) {
      const master = this.results.find(r => r.device === 'master' && !r.error);
      return !!master && result !== master && effective(result.verdict) !== effective(master.verdict);
    },
    badge(verdict) {
      return BADGES[verdict] || 'bg-secondary';
    },
    label(result) {
      return result.verdict === 'default-accept' ? result.reason : result.verdict;
    },
    clear() {
      this.latest++;
      this.checked = null;
      this.error = '';
      this.setResults([]);
    },
    check() {
      this.checked = { mac: this.mac, interface: this.interface };
      this.send(this.checked);
    },
    send(query) {
      this.error = '';
      const id = ++this.latest;
      axios.post('/api/acl/check', { ...query })
        .then(response => { if (id === this.latest) this.setResults(response.data.results); })
        .catch(error => {
          console.error(error);
          if (id !== this.latest) return;
          this.checked = null;
          this.error = (error.response && error.response.data && error.response.data.error) || error.message;
          this.setResults([]);
        });
    },
  },
};
</script>

<style>
/* a MAC fits in about 17 characters: the row sizes to that, not to the page */
.mac-check .input-group {
  max-width: 28rem;
}
/* the MAC input keeps room for a whole MAC */
.mac-check .mac-input {
  min-width: 12rem;
}
.mac-check .iface-select {
  flex: 0 1 auto;
  width: auto;
  min-width: 0;
  max-width: 40%;
  padding-left: 0.25rem;
  padding-right: 1.75rem;
}
/* phones: the MAC input gets its own line, the interface select and Check share the next.
   !important: Bootstrap's input-group rules (radius, margin) out-rank any selector that stays readable here. */
@media (max-width: 575.98px) {
  .mac-check .mac-input {
    flex: 1 0 100%;
    border-radius: var(--bs-border-radius) var(--bs-border-radius) 0 0 !important;
    margin-bottom: calc(-1 * var(--bs-border-width));
  }
  .mac-check .iface-select {
    flex: 1 1 0;
    max-width: none;
    margin-left: 0 !important;
    padding-left: 0.75rem;
    border-radius: 0 0 0 var(--bs-border-radius) !important;
  }
  .mac-check .btn {
    border-radius: 0 0 var(--bs-border-radius) 0 !important;
  }
}
@media (min-width: 576px) {
  .mac-check .input-group {
    flex-wrap: nowrap;
  }
}
/* the accent Check button sits right next to the select: keep its ring inside, away from the accent fill */
.mac-check .iface-select:focus {
  outline-offset: calc(-1 * var(--p-focus-width));
}
</style>
