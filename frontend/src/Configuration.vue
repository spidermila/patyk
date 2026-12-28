<template>
  <section class="configuration-page">
    <div class="page-narrow">
      <h1 class="text-center">Configuration</h1>
      <div v-if="loadError" class="alert alert-danger load-error" role="alert">{{ loadError }}</div>
      <dl v-if="configuration" class="row">
        <dt class="col-sm-3">Log Directory</dt>
        <dd class="col-sm-9">{{ configuration.global.log_dir }}</dd>
        <dt class="col-sm-3">Username</dt>
        <dd class="col-sm-9">{{ configuration.global.username }}</dd>
        <dt class="col-sm-3">Port</dt>
        <dd class="col-sm-9">{{ configuration.global.port }}</dd>
      </dl>
    </div>
    <template v-if="configuration">
      <h2 class="h4">Network Devices</h2>
      <div v-if="done" ref="done" tabindex="-1" class="alert alert-success done">{{ done }}</div>
      <div v-if="error" ref="error" tabindex="-1" class="alert alert-danger error">{{ error }}</div>
      <p v-if="!configuration.devices.length" class="no-devices">No devices yet.</p>
      <table v-else class="table table-striped table-sm table-stack">
        <thead>
          <tr><th>Name</th><th>Address</th><th>Type</th><th>Port</th><th>Username</th><th><span class="visually-hidden">Actions</span></th></tr>
        </thead>
        <tbody>
          <tr v-for="device in configuration.devices" :key="device.name">
            <td data-label="Name">{{ device.name }}</td>
            <td data-label="Address">{{ device.address }}</td>
            <td data-label="Type">{{ device.type === 'capsman' ? 'Legacy CAPsMAN' : 'wifi package' }}</td>
            <td data-label="Port">{{ port(device) }}</td>
            <td data-label="Username">{{ username(device) }}</td>
            <td class="actions">
              <button type="button" class="btn btn-secondary btn-sm me-2 edit" :aria-label="'Edit ' + device.name" :disabled="!!busy" @click="openForm(device, $event)">Edit</button>
              <button type="button" class="btn btn-danger btn-sm remove" :aria-label="'Remove ' + device.name" :disabled="!!busy" @click="removing = device">Remove</button>
            </td>
          </tr>
        </tbody>
      </table>
      <div class="page-narrow">
        <button ref="add" type="button" class="btn btn-primary btn-sm mb-3 add-device" :disabled="!!busy" @click="openForm(null, $event)">Add device</button>
        <form v-if="form" class="device-form" novalidate @submit.prevent="save">
          <h3 class="h5">{{ original ? `Edit ${original.name}` : 'Add device' }}</h3>
          <p v-if="original" class="text-muted note">A new address, port, username or type is treated as the same router. For different hardware, remove the device and add it again.</p>
          <p v-else class="text-muted note">Adding a device writes nothing to it. After that, master edits and Sync will write to this router.</p>
          <fieldset :disabled="!!busy">
            <div v-for="field in FIELDS" :key="field.id" class="mb-2">
              <label :for="'device-' + field.id">{{ field.label }}</label>
              <select v-if="field.id === 'type'" id="device-type" ref="type" v-model="form.type" class="form-select" :class="{ 'is-invalid': errors.type }" :aria-invalid="errors.type ? 'true' : null" :aria-describedby="errors.type ? 'error-type' : null">
                <option value="">Choose a type</option>
                <option value="capsman">Legacy CAPsMAN</option>
                <option value="wifi">wifi package</option>
              </select>
              <input v-else :id="'device-' + field.id" :ref="field.id" v-model="form[field.id]" type="text" class="form-control" :class="{ 'is-invalid': errors[field.id] }" :inputmode="field.id === 'port' ? 'numeric' : null" autocapitalize="off" autocomplete="off" spellcheck="false" :placeholder="placeholder(field.id)" :aria-invalid="errors[field.id] ? 'true' : null" :aria-describedby="describedBy(field.id)">
              <small v-if="hint(field.id)" :id="'hint-' + field.id" class="d-block text-muted">{{ hint(field.id) }}</small>
              <div v-if="errors[field.id]" :id="'error-' + field.id" class="text-danger field-error">{{ errors[field.id] }}</div>
            </div>
            <div v-if="testError" class="alert alert-danger test-error" role="alert">{{ testError }}</div>
            <div v-if="formError" ref="formError" tabindex="-1" class="alert alert-danger form-error">{{ formError }}</div>
            <div class="d-flex flex-wrap gap-2 mb-2">
              <button ref="testButton" type="button" class="btn btn-secondary btn-sm test" @click="test">{{ busy === 'test' ? 'Testing…' : 'Test connection' }}</button>
              <button type="submit" class="btn btn-primary btn-sm save">{{ busy === 'save' ? 'Saving…' : 'Save' }}</button>
              <button type="button" class="btn btn-secondary btn-sm cancel-form" @click="closeForm">Cancel</button>
            </div>
          </fieldset>
        </form>
        <p class="form-status" role="status">{{ status }}</p>
      </div>
    </template>
    <div class="page-narrow">
      <router-link to="/" class="btn btn-secondary btn-sm">Back</router-link>
    </div>
    <PlanDialog v-if="removing" :preview="NOTHING" :title="`Remove ${removing.name}?`" :confirm-label="busy === 'remove' ? 'Removing…' : 'Remove device'" :busy="busy === 'remove'" hold-while-busy @confirm="remove" @cancel="removing = null">
      <p>Patyk stops managing {{ removing.name }}. The access list on the router is not touched. Its network matches and last-used times are deleted. The master list and the history snapshots are kept.</p>
    </PlanDialog>
  </section>
</template>

<script>
import axios from 'axios';
import PlanDialog from '@/PlanDialog.vue';
import { errorText } from '@/applyError';
import { loadNetworks } from '@/networks';

const FIELDS = [
  { id: 'name', label: 'Name' },
  { id: 'address', label: 'Address' },
  { id: 'port', label: 'Port' },
  { id: 'username', label: 'Username' },
  { id: 'type', label: 'Type' },
];
const NOTHING = { verdict_changes: [], master_changes: [], devices: [] };
// true also while the server is still to refuse a value
const CONTACTING = 'Checking the values. Contacting the router can take up to a minute.';
const TEXTS = {
  unreachable: 'No answer. Check the address and port, and that SSH is enabled on the router.',
  auth_failed: "The router refused the login. Check the username, and that Patyk's SSH key is valid and imported for that user.",
  host_key_rejected: "The router's host key is missing from known_hosts or has changed. Check it and add it to config/known_hosts by hand (see the README), then try again.",
  read_failed: "Logged in, but this type of access list could not be read. Check the type and the user's read permission.",
  error: 'The test failed inside Patyk. Check that the SSH key file and known_hosts are readable and valid; the log has the details.',
};
const FIELD_TEXTS = {
  name_taken: 'Another device already has this name.',
  address_taken: 'Another device already uses this address and port.',
  name_in_history: 'History has snapshots of another router with this name. Choose a different name.',
  'type must be capsman or wifi': 'Choose a type.',
};

export default {
  components: { PlanDialog },
  data() {
    return {
      FIELDS, NOTHING,
      configuration: null,
      form: null,
      original: null, // the device being edited, null while adding
      removing: null,
      busy: '', // '', 'test', 'save' or 'remove'
      contacting: false,
      tested: '',
      testError: '',
      formError: '',
      errors: {},
      done: '',
      error: '',
      loadError: '',
    };
  },
  computed: {
    status() {
      if (this.busy === 'test') return CONTACTING;
      if (this.busy === 'remove') return 'Removing…';
      if (this.busy === 'save') return this.contacting ? CONTACTING : 'Saving…';
      return this.tested;
    },
  },
  watch: {
    // a result or an error says something about the values it was given
    form: {
      deep: true,
      handler() {
        this.clearResults();
      },
    },
  },
  mounted() {
    return this.load();
  },
  methods: {
    port(device) {
      const global = this.configuration.global.port;
      return device.port ?? (global ? `${global} (global)` : '22 (default)');
    },
    username(device) {
      const global = this.configuration.global.username;
      return device.username ?? (global ? `${global} (global)` : 'not set: Patyk skips this device');
    },
    placeholder(field) {
      if (field === 'port') return String(this.configuration.global.port || 22);
      return field === 'username' ? this.configuration.global.username || null : null;
    },
    hint(field) {
      if (field === 'port') return this.configuration.global.port ? 'Empty uses the global value' : 'Empty uses 22';
      if (field !== 'username') return '';
      return this.configuration.global.username ? 'Empty uses the global value' : 'Required: no global username is set';
    },
    describedBy(field) {
      return [this.hint(field) && 'hint-' + field, this.errors[field] && 'error-' + field].filter(Boolean).join(' ') || null;
    },

    load() {
      this.loadError = '';
      return axios.get('/api/configuration')
        .then(response => {
          this.configuration = response.data;
          return true;
        })
        .catch(error => {
          console.error(error);
          const what = this.configuration ? 'Reloading the configuration failed; the list may be out of date' : 'Loading the configuration failed';
          this.loadError = `${what}: ${errorText(error)}.`;
          return false;
        });
    },
    // after a change: this page's list, and the names and banner the others share
    reload() {
      loadNetworks().catch(error => { console.error(error); });
      return this.load();
    },
    async focus(name) {
      await this.$nextTick();
      // a ref inside v-for is an array
      [this.$refs[name]].flat()[0]?.focus();
    },
    clearResults() {
      this.tested = this.testError = this.formError = '';
      this.errors = {};
    },

    openForm(device, event) {
      this.opener = event.currentTarget;
      this.done = this.error = '';
      this.original = device;
      this.form = {
        name: device?.name ?? '', address: device?.address ?? '', port: String(device?.port ?? ''),
        username: device?.username ?? '', type: device?.type ?? '',
      };
      this.opened = { ...this.form };
      return this.focus('name');
    },
    async closeForm() {
      this.form = null;
      await this.$nextTick();
      (this.opener.isConnected ? this.opener : this.$refs.add).focus();
    },
    // what the server tests; a port that is not all digits goes as typed, for its message
    connection() {
      const { address, username, type } = this.form;
      const port = this.form.port.trim();
      return {
        address, type, username: username === '' ? null : username,
        port: port === '' ? null : /^\d+$/.test(port) ? Number(port) : port,
      };
    },
    start(action) {
      this.busy = action;
      this.done = this.error = '';
      this.clearResults();
    },

    async test() {
      const body = this.connection();
      if (this.original) body.device = this.original.name;
      this.start('test');
      let target = 'testButton';
      try {
        const { data } = await axios.post('/api/devices/test', body);
        if (data.success) this.tested = `Connection works: ${data.rules} ${data.rules === 1 ? 'rule' : 'rules'} read.`;
        else this.testError = TEXTS[data.result] || data.result;
      } catch (error) {
        target = await this.failed(error, `The test request failed: ${errorText(error)}.`);
      }
      this.busy = '';
      await this.focus(target);
    },

    async save() {
      const original = this.original;
      const values = { name: this.form.name, ...this.connection() };
      // only what was changed here: the rest may have changed in another tab since
      const changed = Object.keys(values).filter(key => !original || this.form[key] !== this.opened[key]);
      const body = Object.fromEntries(changed.map(key => [key, values[key]]));
      if (original) body.device = original.name;
      // a rename alone needs no router
      this.contacting = changed.some(key => key !== 'name');
      this.start('save');
      let target = 'done';
      try {
        const { data } = await axios.post(original ? '/api/devices/update' : '/api/devices', body);
        let done = `${data.device.name} ${original ? 'saved' : 'added'}.`;
        if (!data.loaded) done += ' Reading its data failed; use Refresh on the Networks page.';
        if (data.in_history) done += ' History has snapshots of a router with this name; rolling back to one would write to this router.';
        this.form = null;
        await this.reload();
        this.done = done;
      } catch (error) {
        target = await this.failed(error, `The request to Patyk failed: ${errorText(error)}. Check the device list before trying again.`);
        // without an answer from Patyk it is not known whether the change was made
        if (!error.response?.data?.error) await this.reload();
      }
      this.busy = '';
      await this.focus(target);
    },

    // shows why a test or save was refused; the name of what to focus
    async failed(error, otherwise) {
      const { status, data } = error.response || {};
      const code = data?.error;
      if (status === 404 && code === 'device not found') return this.gone();
      console.error(error);
      if (data?.field in this.form) {
        this.errors = { [data.field]: FIELD_TEXTS[code] || code };
        return data.field;
      }
      if (code === 'storage error') this.formError = 'Nothing was saved: the database write failed.';
      else this.formError = TEXTS[code] ? `Nothing was saved. ${TEXTS[code]}` : otherwise;
      return 'formError';
    },

    async gone() {
      this.form = null;
      const reloaded = await this.reload();
      this.error = reloaded ? 'That device no longer exists; the list was reloaded.' : 'That device no longer exists.';
      return 'error';
    },

    async remove() {
      const { name } = this.removing;
      this.start('remove');
      let target = 'done';
      try {
        await axios.post('/api/devices/delete', { device: name, confirm: true });
        this.removing = null;
        if (this.original?.name === name) this.form = null;
        await this.reload();
        this.done = `${name} removed.`;
      } catch (error) {
        this.removing = null;
        if (error.response?.status === 404) target = await this.gone();
        else {
          console.error(error);
          target = 'error';
          await this.reload();
          this.error = error.response?.data?.error === 'storage error'
            ? 'Nothing was removed: the database write failed.'
            : `The request to Patyk failed: ${errorText(error)}. Check the device list before trying again.`;
        }
      }
      this.busy = '';
      await this.focus(target);
    },
  },
};
</script>

<style scoped>
td {
  overflow-wrap: anywhere;
}
.actions {
  white-space: nowrap;
}
/* keep a focused message or field clear of the sticky app header */
.done, .error, .form-error, .form-control, .form-select {
  scroll-margin-top: 6rem;
}
</style>
