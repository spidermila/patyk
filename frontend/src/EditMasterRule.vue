<template>
  <section class="edit-master-rule-page">
    <div class="page-narrow">
      <h1 class="text-center">{{ isNew ? 'Add master rule' : 'Edit master rule' }}</h1>
      <div v-if="error" class="alert alert-danger">{{ error }}</div>
      <ul v-if="results.length" class="list-unstyled device-results">
        <li v-for="r in results" :key="r.device">
          {{ r.device }}: {{ r.error || r.result }}<span v-if="r.verified === false"> (not verified)</span>
        </li>
      </ul>
      <form v-if="!missing" @submit.prevent="save">
        <div class="row mb-3">
          <div class="col-sm-7">
            <label for="comment">Comment</label>
            <input type="text" v-model="rule.comment" class="form-control" :class="{ 'is-invalid': field === 'comment' }" id="comment">
          </div>
          <div class="col-sm-7">
            <label for="mac">MAC Address (empty = any)</label>
            <input type="text" v-model="rule.mac" class="form-control" :class="{ 'is-invalid': field === 'mac' }" id="mac">
          </div>
          <div class="col-sm-7">
            <label for="network">Network</label>
            <select id="network" class="form-select" :class="{ 'is-invalid': field === 'interface' && isToken }" :value="isToken ? rule.interface : ''" @change="rule.interface = $event.target.value">
              <option value="">none: name an interface below</option>
              <option v-for="n in choices" :key="n.token" :value="n.token">{{ n.name }}</option>
            </select>
            <small class="text-muted">The rule is written to each router with that router's own interface list.</small>
          </div>
          <div v-if="!isToken" class="col-sm-7">
            <label for="interface">Interface (empty = any)</label>
            <input type="text" v-model="rule.interface" class="form-control" :class="{ 'is-invalid': field === 'interface' }" id="interface" list="interfaces">
            <datalist id="interfaces">
              <option v-for="name in plain" :key="name" :value="name"></option>
            </datalist>
          </div>
          <div class="col-sm-7">
            <label for="action">Action</label>
            <select v-model="rule.action" class="form-select" :class="{ 'is-invalid': field === 'action' }" id="action">
              <option value="accept">accept</option>
              <option value="reject">reject</option>
            </select>
          </div>
          <div class="col-sm-7 mt-2">
            <label><input type="checkbox" v-model="rule.disabled" id="disabled"> Disabled</label>
          </div>
          <div class="d-grid gap-2 d-md-flex mt-3">
            <button type="submit" class="btn btn-primary btn-sm" :disabled="saving">Save</button>
            <router-link to="/acl" class="btn btn-secondary btn-sm">Cancel</router-link>
          </div>
        </div>
      </form>
    </div>
    <br>
  </section>
</template>

<script>
import axios from 'axios';
import { errorText } from '@/applyError';
import { loadNetworks } from '@/networks';

const keyOf = r => ({ mac: r.mac, interface: r.interface, action: r.action });
const sameKey = (a, b) => a.mac === b.mac && a.interface === b.interface && a.action === b.action;

export default {
  data() {
    return {
      rule: { comment: '', mac: '', interface: '', action: 'accept', disabled: false },
      interfaces: [],
      networks: [],
      results: [],
      error: '',
      field: '',
      missing: false,
      savedId: '',
      originalKey: null,
      failed: false,
      saving: false,
    };
  },
  computed: {
    isNew() {
      return !this.$route.params.id && !this.savedId;
    },
    isToken() {
      return this.rule.interface.startsWith('@');
    },
    plain() {
      return this.interfaces.filter(name => !name.startsWith('@'));
    },
    // a token whose network was deleted stays selectable, so saving does not silently change it
    choices() {
      const known = this.networks.some(n => n.token === this.rule.interface);
      return this.isToken && !known
        ? [...this.networks, { token: this.rule.interface, name: 'unknown network' }]
        : this.networks;
    },
  },
  mounted() {
    axios.get('/api/acl/interfaces')
      .then(response => { this.interfaces = response.data; })
      .catch(error => { console.error(error); });
    loadNetworks()
      .then(data => { this.networks = data.networks; })
      .catch(error => { console.error(error); });
    if (this.isNew) return;
    axios.get('/api/master')
      .then(response => {
        const found = response.data.rules.find(r => r.id === this.$route.params.id);
        if (found) {
          this.rule = { ...found };
          this.originalKey = keyOf(found);
        }
        else {
          this.error = 'rule not found';
          this.missing = true;
        }
      })
      .catch(error => { this.error = errorText(error); });
  },
  methods: {
    save() {
      const { comment, mac, interface: iface, action, disabled } = this.rule;
      const body = { comment, mac, interface: iface, action, disabled };
      const id = this.$route.params.id || this.savedId;
      const key = keyOf(body);
      const previous = this.failed && !sameKey(this.originalKey, key)
        ? { previous_key: this.originalKey } : {};
      this.error = '';
      this.field = '';
      this.results = [];
      this.saving = true;
      axios.post(this.isNew ? '/api/master/rule' : '/api/master/rule/update', this.isNew ? body : { id, ...body, ...previous })
        .then(() => { this.$router.push('/acl'); })
        .catch(error => {
          console.error(error);
          const data = (error.response && error.response.data) || {};
          this.error = errorText(error, ' Save again to retry.');
          this.field = data.field || '';
          this.results = data.results || [];
          if (data.rule) {
            this.savedId = data.rule.id;
            this.failed = true;
            if (!this.originalKey) this.originalKey = key;
          }
        })
        .finally(() => { this.saving = false; });
    },
  },
};
</script>
