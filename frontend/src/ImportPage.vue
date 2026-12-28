<template>
  <section class="import-page">
    <div>
      <h1 class="text-center">Import master list</h1>
      <div v-if="error" class="alert alert-danger" role="alert">{{ error }}</div>
      <div v-if="initialised === false" class="alert alert-info state-uninitialised">
        The master list is not initialised. Nothing is written to the routers.
      </div>
      <div v-if="initialised" class="alert alert-warning state-initialised">
        The master list already exists. Importing replaces it.
        <label class="ms-2">
          <input type="checkbox" class="replace" v-model="replace"> Replace existing master list
        </label>
      </div>
      <div v-if="preview">
        <p class="summary">
          {{ preview.rules.length }} rules, {{ preview.conflicts.length }} conflicts to resolve.
        </p>
        <div v-for="(c, i) in preview.conflicts" :key="i" class="conflict card mb-2 p-2">
          <div class="conflict-title">
            {{ ruleOf(c).mac || 'any MAC' }} on {{ ruleOf(c).interface || 'any interface' }},
            {{ ruleOf(c).action }}: {{ c.field }}
          </div>
          <div v-if="c.field === 'disabled' && ruleOf(c).comment" class="conflict-comment">{{ ruleOf(c).comment }}</div>
          <label v-for="(value, device) in c.values" :key="device" class="me-3">
            <input type="radio" :name="'conflict-' + i" :value="device" v-model="picked[i]">
            {{ device }}: {{ label(c.field, value) }}
          </label>
        </div>
        <div v-if="preview.contradictions.length" class="alert alert-warning contradictions">
          Contradicting rules (same MAC and interface, opposite actions):
          <div v-for="(c, i) in preview.contradictions" :key="i">
            {{ c.mac || 'any MAC' }} on {{ c.interface || 'any interface' }} ({{ c.devices.join(', ') }})
          </div>
        </div>
        <div v-if="preview.duplicates.length" class="alert alert-warning duplicates">
          Duplicate rules, only the first is kept:
          <div v-for="(d, i) in preview.duplicates" :key="i">{{ d.device }}: {{ d.key }}</div>
        </div>
        <div class="d-grid gap-2 d-md-flex">
          <button class="btn btn-primary btn-sm confirm" :disabled="initialised && !replace" @click="confirm">
            Confirm import
          </button>
          <router-link to="/acl" class="btn btn-secondary btn-sm">Cancel</router-link>
        </div>
      </div>
    </div>
    <br>
  </section>
</template>

<script>
import axios from 'axios';
import io from 'socket.io-client';
import { ERRORS, noteDevices } from '@/networks';

const errorText = (error) => {
  const code = error.response && error.response.data && error.response.data.error;
  return ERRORS[code] || code || error.message;
};

export default {
  data() {
    return {
      initialised: null,
      replace: false,
      preview: null,
      picked: {},
      error: '',
      socket: null,
    };
  },
  mounted() {
    this.load();
    this.socket = io();
    this.socket.on('master_update', (data) => {
      noteDevices(data.devices);
      this.initialised = data.initialised;
      // a router is back: preview it
      if (data.devices?.length && this.error === ERRORS.no_devices) {
        this.error = '';
        this.load();
      }
    });
  },
  beforeUnmount() {
    this.socket.disconnect();
  },
  methods: {
    load() {
      axios.get('/api/master')
        .then(response => {
          noteDevices(response.data.devices);
          this.initialised = response.data.initialised;
        })
        .catch(error => { this.error = errorText(error); });
      axios.post('/api/master/import/preview')
        .then(response => {
          this.preview = response.data;
          response.data.conflicts.forEach((c, i) => { this.picked[i] = Object.keys(c.values).find(d => c.values[d] === c.default); });
        })
        // an older preview would name routers that cannot be imported now
        .catch(error => { this.preview = null; this.error = errorText(error); });
    },
    ruleOf(c) {
      return this.preview.rules.find(r => `${r.mac}|${r.interface}|${r.action}` === c.key);
    },
    label(field, value) {
      if (field === 'disabled') return value ? 'disabled' : 'enabled';
      return value === '' ? '(empty)' : value;
    },
    confirm() {
      const choices = {};
      this.preview.conflicts.forEach((c, i) => {
        choices[c.key] = { ...choices[c.key], [c.field]: c.values[this.picked[i]] };
      });
      this.error = '';
      axios.post('/api/master/import', { choices, replace: this.replace })
        .then(() => { this.$router.push('/acl'); })
        .catch(error => {
          this.error = errorText(error);
          if (error.response && error.response.status === 409) this.load();
        });
    },
  },
};
</script>
