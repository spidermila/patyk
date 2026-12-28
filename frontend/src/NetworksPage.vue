<template>
  <section class="networks-page">
    <div class="d-flex justify-content-between align-items-center mb-2">
      <h1 class="mb-0">Networks</h1>
      <button @click="refresh"
              :disabled="busy"
              class="btn btn-primary btn-sm refresh">
              {{ refreshing ? 'Refreshing…' : 'Refresh' }}
      </button>
    </div>
    <p class="text-muted">A network is a name for the interface list that rules use; each router has its own list for it. VLANs and SSIDs are shown to help you match the lists of different routers.</p>
    <div v-if="error" class="alert alert-danger" role="alert">{{ error }}</div>
    <div role="status">
      <p v-for="d in readFailed" :key="d.name" class="text-warning mb-1 read-failed">Reading {{ d.name }} failed at the last refresh<template v-if="d.state !== 'unknown'">; its data may be old</template>.</p>
    </div>
    <template v-if="data">
      <div v-if="data.proposals.length" class="proposals mb-4">
        <h2 class="h4">To confirm <span class="badge bg-warning text-dark pending-count">{{ data.pending }}</span></h2>
        <p class="text-muted">Nothing changes until you confirm. Pick the network of each interface list, or ignore a list that rules never use.</p>
        <div v-for="group in groups" :key="group.device" class="proposal-group mb-3">
          <h3 class="h5">{{ group.device }} <span v-if="group.isNew" class="badge bg-secondary new-router">New router</span></h3>
          <table class="table table-sm table-stack proposal-table">
            <thead><tr><th>List</th><th>VLANs</th><th>SSIDs</th><th>Why</th><th>Network</th></tr></thead>
            <tbody>
              <tr v-for="p in group.items" :key="p.list" class="proposal">
                <td data-label="List">{{ p.list }}</td>
                <td data-label="VLANs">{{ vlans(p) }}</td>
                <td data-label="SSIDs">{{ ssids(p) }}</td>
                <td data-label="Why"><span :class="['badge', 'reason', REASONS[p.reason].badge]">{{ REASONS[p.reason].text }}</span></td>
                <td data-label="Network">
                  <label class="visually-hidden" :for="'choice-' + key(p)">Network of {{ p.list }} on {{ p.device }}</label>
                  <select :id="'choice-' + key(p)" v-model="choice[key(p)]" class="form-select form-select-sm choice">
                    <option value="" disabled>Choose a network</option>
                    <option v-for="n in data.networks" :key="n.id" :value="'id:' + n.id">{{ n.name }}</option>
                    <option value="new">New network</option>
                    <option value="ignore">Ignore this list</option>
                  </select>
                  <input v-if="choice[key(p)] === 'new'" v-model="newName[key(p)]" type="text" maxlength="40" class="form-control form-control-sm mt-1 new-name" :aria-label="'Name of the new network for ' + p.list + ' on ' + p.device">
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <button class="btn btn-primary confirm-all" :disabled="busy || !canConfirm" @click="confirmAll">Confirm all</button>
        <span v-if="!canConfirm" class="text-muted ms-2 confirm-hint">Choose a network for every list first.</span>
      </div>

      <div class="networks mb-4">
        <h2 class="h4">Networks</h2>
        <form class="d-flex gap-2 mb-3 create-form" @submit.prevent="create">
          <input v-model="createName" type="text" maxlength="40" class="form-control form-control-sm create-name" aria-label="Name of a new network" placeholder="New network name">
          <button type="submit" class="btn btn-primary btn-sm create" :disabled="busy || !createName.trim()">Add network</button>
        </form>
        <p v-if="!data.networks.length" class="no-networks">No networks yet.</p>
        <div v-for="n in data.networks" :key="n.id" class="network border rounded p-2 mb-3">
          <div class="d-flex flex-wrap gap-2 align-items-center mb-2">
            <label class="visually-hidden" :for="'name-' + n.id">Name of network {{ n.name }}</label>
            <input :id="'name-' + n.id" v-model="renames[n.id]" type="text" maxlength="40" class="form-control form-control-sm network-name">
            <button class="btn btn-secondary btn-sm rename" :disabled="busy || !renames[n.id].trim() || renames[n.id].trim() === n.name" @click="rename(n)">Rename</button>
            <button class="btn btn-danger btn-sm remove" :disabled="busy || n.rules > 0" :title="n.rules ? 'Master rules use this network' : ''" @click="remove(n)">Delete</button>
            <small v-if="n.rules" class="text-muted rules-count">{{ n.rules }} master {{ n.rules === 1 ? 'rule uses' : 'rules use' }} it</small>
          </div>
          <p v-for="d in warnMissing(n)" :key="d" class="text-warning mb-1 missing-on">Not on {{ d }}: master rules on this network are not written there.</p>
          <p v-for="m in emptyLists(n)" :key="m.device + '|' + m.list" class="text-warning mb-1 empty-list">{{ emptyText(m) }}</p>
          <table v-if="n.members.length" class="table table-sm table-stack mb-0 member-table">
            <thead><tr><th>Router</th><th>List</th><th>VLANs</th><th>SSIDs</th><th>State</th><th>Move</th><th></th></tr></thead>
            <tbody>
              <tr v-for="m in n.members" :key="m.device + '|' + m.list" class="member">
                <td data-label="Router">{{ m.device }}</td>
                <td data-label="List">{{ m.list }}</td>
                <td data-label="VLANs">{{ vlans(m) }}</td>
                <td data-label="SSIDs">{{ ssids(m) }}</td>
                <td data-label="State"><span :class="['member-state', memberWarning(m) ? 'text-warning' : 'text-muted']">{{ memberWarning(m) || 'ok' }}</span></td>
                <td data-label="Move">
                  <label class="visually-hidden" :for="'move-' + n.id + '-' + key(m)">Move {{ m.list }} on {{ m.device }} to another network</label>
                  <select :id="'move-' + n.id + '-' + key(m)" class="form-select form-select-sm move" :disabled="busy || data.networks.length < 2" @change="move(m, $event.target.value); $event.target.value = ''">
                    <option value="">Move to</option>
                    <option v-for="o in data.networks.filter(x => x.id !== n.id)" :key="o.id" :value="o.id">{{ o.name }}</option>
                  </select>
                </td>
                <td><button class="btn btn-secondary btn-sm unassign" :disabled="busy" @click="unassign(m)">Unassign</button></td>
              </tr>
            </tbody>
          </table>
          <p v-else class="text-muted mb-0 no-members">No router list yet.</p>
        </div>
      </div>

      <div class="routers mb-4">
        <h2 class="h4">Routers</h2>
        <div v-for="d in data.devices" :key="d.name" class="router mb-3">
          <h3 class="h5">{{ d.name }}</h3>
          <p v-if="d.state === 'unknown'" class="text-warning mb-1 networks-unknown">Networks unknown: the interface lists of this router were not read.</p>
          <table v-else-if="d.lists.length" class="table table-sm table-stack list-table">
            <thead><tr><th>List</th><th>VLANs</th><th>SSIDs</th><th>Interfaces</th><th>Network</th></tr></thead>
            <tbody>
              <tr v-for="item in d.lists" :key="item.list" class="router-list">
                <td data-label="List">{{ item.list }}</td>
                <td data-label="VLANs">{{ vlans(item) }}</td>
                <td data-label="SSIDs">{{ ssids(item) }}</td>
                <td data-label="Interfaces">{{ item.interfaces.length }}</td>
                <td data-label="Network">{{ mapped(item) }}</td>
              </tr>
            </tbody>
          </table>
          <p v-for="u in d.unlisted" :key="u.vlan_id" class="text-warning mb-1 unlisted">VLAN {{ vlanLabel(u) }} has no interface list on {{ d.name }}.</p>
        </div>
      </div>

      <div v-if="data.links.length" class="links mb-4">
        <h2 class="h4">Link master rules</h2>
        <p>{{ data.links.length }} master {{ data.links.length === 1 ? 'rule names an interface list' : 'rules name interface lists' }} that a network owns. Linking writes each router its own list name.</p>
        <button class="btn btn-warning btn-sm link" :disabled="busy" @click="openLink">Link (preview)</button>
      </div>
      <div v-if="data.unknown_tokens.length" class="alert alert-warning unknown-tokens">
        {{ data.unknown_tokens.length }} master {{ data.unknown_tokens.length === 1 ? 'rule references' : 'rules reference' }} a deleted network (from a rollback); edit or delete {{ data.unknown_tokens.length === 1 ? 'it' : 'them' }} on the ACL page.
      </div>
    </template>
    <PlanDialog v-if="plan" :key="plan.preview.state" :preview="plan.preview" title="Link master rules to networks" :notice="plan.notice" :busy="busy" @confirm="confirmLink" @cancel="plan = null" />
  </section>
</template>

<script>
import axios from 'axios';
import PlanDialog from '@/PlanDialog.vue';
import { errorText, failedDevices } from '@/applyError';
import { ERRORS, loadNetworks } from '@/networks';

const REASONS = {
  same_vlan: { text: 'same VLAN id', badge: 'bg-success' },
  same_ssid: { text: 'same SSID', badge: 'bg-success' },
  same_name: { text: 'same name', badge: 'bg-success' },
  new: { text: 'new network', badge: 'bg-secondary' },
  ambiguous: { text: 'ambiguous: choose', badge: 'bg-warning text-dark' },
};
const LINK = '/api/networks/link';

export default {
  name: 'NetworksPage',
  components: { PlanDialog },
  data() {
    return {
      REASONS,
      data: null,
      choice: {},
      newName: {},
      renames: {},
      createName: '',
      plan: null,
      busy: false,
      refreshing: false,
      error: '',
    };
  },
  computed: {
    readFailed() {
      return this.data && !this.refreshing ? this.data.devices.filter(d => d.read_failed) : [];
    },
    groups() {
      return this.data.devices
        .map(d => ({ device: d.name, isNew: d.state === 'new', items: this.data.proposals.filter(p => p.device === d.name) }))
        .filter(g => g.items.length);
    },
    canConfirm() {
      return this.data.proposals.every(p => {
        const picked = this.choice[this.key(p)];
        return picked && (picked !== 'new' || this.newName[this.key(p)].trim());
      });
    },
  },
  mounted() {
    return this.load();
  },
  methods: {
    key(item) {
      // names may differ only in punctuation; keep them apart
      return encodeURIComponent(`${item.device}|${item.list}`);
    },
    vlans(item) {
      return item.vlan_ids.length ? item.vlan_ids.join(', ') : 'none';
    },
    ssids(item) {
      return item.ssids.length ? item.ssids.join(', ') : 'none';
    },
    mapped(item) {
      if (item.mapped === 'ignored') return 'ignored';
      const found = this.data.networks.find(n => n.id === item.network);
      return found ? found.name : 'not confirmed';
    },
    memberWarning(m) {
      if (m.state === 'stale') return 'stale: the list is not on the router';
      if (m.state === 'gone') return 'the router is no longer configured';
      if (m.state === 'unknown') return 'networks unknown';
      return m.vlan_ids.length || m.ssids.length ? '' : 'no VLAN or SSID: no datapath assigns this list';
    },
    warnMissing(n) {
      return n.rules ? n.missing_on : [];
    },
    vlanLabel(u) {
      return u.ssids.length ? `${u.vlan_id} (${u.ssids.join(', ')})` : String(u.vlan_id);
    },
    emptyText(m) {
      const unlisted = this.data.devices.find(d => d.name === m.device).unlisted;
      const likely = unlisted.length ? ` (VLANs without an interface list: ${unlisted.map(this.vlanLabel).join(', ')})` : '';
      return `Patyk found no VLAN, SSID or AP interface for the interface list ${m.list} on ${m.device}, so rules on it may match nothing there${likely}. Check that interface-list is set on the datapath.`;
    },
    // a mapped list for which Patyk read no VLAN, SSID or AP interface: rules on it may match nothing
    emptyLists(n) {
      return n.members.filter(m => m.state === 'ok' && !m.vlan_ids.length && !m.ssids.length && !m.interfaces.length);
    },
    // a proposal's pre-selection; a row the user changed keeps its choice and name, unless its network is gone
    preselect(proposals, networks) {
      const pick = p => {
        const net = p.network;
        return [net === null ? '' : typeof net === 'object' ? 'new' : 'id:' + net, net && typeof net === 'object' ? net.new : ''];
      };
      const was = Object.fromEntries((this.data ? this.data.proposals : []).map(p => [this.key(p), pick(p)]));
      const choice = {};
      const newName = {};
      proposals.forEach(p => {
        const k = this.key(p);
        const [dChoice, dName] = pick(p);
        const [wChoice, wName] = was[k] || ['', ''];
        const old = this.choice[k];
        const oldName = this.newName[k];
        const named = oldName !== undefined && oldName !== wName;
        const changed = old !== undefined && old !== wChoice && (!old.startsWith('id:') || networks.some(n => 'id:' + n.id === old));
        choice[k] = changed || (old === 'new' && named) ? old : dChoice;
        newName[k] = named ? oldName : dName;
      });
      this.choice = choice;
      this.newName = newName;
    },
    load() {
      return loadNetworks()
        .then(data => {
          const saved = Object.fromEntries((this.data ? this.data.networks : []).map(n => [n.id, n.name]));
          // a name typed but not saved stays
          this.renames = Object.fromEntries(data.networks.map(n => {
            const typed = n.id in saved ? this.renames[n.id].trim() : n.name;
            return [n.id, typed !== saved[n.id] && typed !== n.name ? this.renames[n.id] : n.name];
          }));
          this.preselect(data.proposals, data.networks);
          this.data = data;
        })
        .catch(error => { this.error = errorText(error); });
    },
    // rereads every router (seconds), then the page
    refresh() {
      this.busy = true;
      this.refreshing = true;
      this.error = '';
      return axios.get('/api/candidates/refresh')
        .then(() => this.load())
        .catch(error => {
          console.error(error);
          this.error = errorText(error);
        })
        .finally(() => { this.busy = false; this.refreshing = false; });
    },
    // one DB-only change, then the page and the shared names are reloaded
    send(url, body) {
      this.busy = true;
      this.error = '';
      return axios.post(url, body)
        .then(() => this.load())
        .catch(error => {
          console.error(error);
          const code = error.response && error.response.data && error.response.data.error;
          this.error = ERRORS[code] || errorText(error);
        })
        .finally(() => { this.busy = false; });
    },
    confirmAll() {
      const items = this.data.proposals.map(p => {
        const picked = this.choice[this.key(p)];
        const network = picked === 'ignore' ? 'ignore'
          : picked === 'new' ? { new: this.newName[this.key(p)].trim() } : Number(picked.slice(3));
        return { device: p.device, list: p.list, network };
      });
      return this.send('/api/networks/confirm', { items });
    },
    create() {
      return this.send('/api/networks', { name: this.createName }).then(() => { if (!this.error) this.createName = ''; });
    },
    rename(n) {
      return this.send('/api/networks/update', { id: n.id, name: this.renames[n.id] });
    },
    remove(n) {
      if (!window.confirm(`Delete the network ${n.name}? Its lists go back to "to confirm".`)) return;
      return this.send('/api/networks/delete', { id: n.id });
    },
    move(m, network) {
      return this.send('/api/networks/member', { device: m.device, list: m.list, network: Number(network) });
    },
    unassign(m) {
      return this.send('/api/networks/member/delete', { device: m.device, list: m.list });
    },
    openLink() {
      this.busy = true;
      this.error = '';
      return axios.post(LINK, { dry_run: true })
        .then(response => { this.plan = { preview: response.data }; })
        .catch(error => { this.error = errorText(error); })
        .finally(() => { this.busy = false; });
    },
    confirmLink(accepted) {
      const { preview } = this.plan;
      this.busy = true;
      this.error = '';
      return axios.post(LINK, { confirm: true, state: preview.state, accept_verdict_changes: accepted })
        .then(() => { this.plan = null; return this.load(); })
        .catch(error => {
          console.error(error);
          const data = error.response && error.response.data;
          if (data && data.preview) {
            this.plan = { preview: data.preview, notice: 'The routers changed since the preview; review the new plan.' };
            return;
          }
          this.plan = null;
          const failed = failedDevices(error);
          this.error = failed.length
            ? 'Not applied on: ' + failed.map(r => `${r.device} (${r.error || 'not verified'})`).join(', ') + '.'
            : errorText(error);
          return this.load();
        })
        .finally(() => { this.busy = false; });
    },
  },
};
</script>
