<template>
  <section class="raw-acl-page">
    <h1>Raw per-device ACL</h1>
    <div><MacCheck :refresh="aclRules" @result="onCheckResult" /></div>
    <div v-if="error" class="alert alert-danger">{{ error }}</div>
    <div class="table-responsive" tabindex="0" role="region" aria-label="Raw ACL rules">
      <table class="table table-striped table-sm w-100">
        <thead>
          <tr>
            <th>#</th>
            <th>Device</th>
            <th @dblclick="toggleComment" class="comment-header">Comment</th>
            <th @dblclick="toggleMac" class="mac-header">MAC Addr.</th>
            <th>Interface</th>
            <th>Action</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="rule in aclRules" :key="rule.device + rule.id" :class="[getClass(rule), { 'acl-match': isMatch(rule) }]">
            <td>{{ rule.number }}</td>
            <td>{{ rule.device }}</td>
            <td @dblclick="toggleComment" :class="{'full-comment': showFullComment}">
              <span class="comment">{{ rule.comment }}
                <span v-if="!rule.active && rule.deactivated_by != null"> (Deactivated by: {{ rule.deactivated_by }})</span>
                <span v-if="!rule.active && rule.overruled_by != null"> (Overruled by: {{ rule.overruled_by }})</span>
                <span v-if="!rule.active && rule.redundant_by != null"> (Redundant by: {{ rule.redundant_by }})</span>
              </span>
            </td>
            <td @dblclick="toggleMac" :class="{'full-mac': showFullMac}">
              <span class="mac-address">{{ rule.mac }}</span>
            </td>
            <td>{{ rule.interface }}</td>
            <td>{{ rule.action }}</td>
            <td>
              <div class="d-grid gap-2 d-md-flex">
                <button :class="rule.disabled ? 'btn btn-outline-secondary btn-sm' : 'btn btn-success btn-sm'"
                        :disabled="rule.isProcessing"
                        @click="toggleRule(rule)">
                  {{ rule.disabled ? 'Disabled' : 'Enabled' }}
                </button>
                <router-link :to="{ name: 'EditRule', params: { device: rule.device, ruleId: rule.id } }" class="btn btn-primary btn-sm">Edit</router-link>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>

<script>
import axios from 'axios';
import io from 'socket.io-client';
import MacCheck from '@/MacCheck.vue';
import { noteDevices } from '@/networks';

export default {
  components: { MacCheck },
  data() {
    return {
      matched: new Set(),
      aclRules: [],
      showFullMac: false,
      showFullComment: false,
      error: '',
      socket: null,
    };
  },
  mounted() {
    axios.get('/api/acl')
      .then(response => {
        this.setRules(response.data);
      })
      .catch(error => {
        console.error(error);
      });

    this.socket = io();
    this.socket.on('connect', () => {
      console.log('Connected to WebSocket server');
    });
    this.socket.on('master_update', (data) => {
      noteDevices(data.devices);
    });
    this.socket.on('acl_update', (data) => {
      this.setRules(data);
    });
  },
  beforeUnmount() {
    this.socket.disconnect();
  },
  methods: {
    setRules(rules) {
      rules.forEach(rule => { rule.isProcessing = false; });
      this.aclRules = rules;
      const present = new Set(rules.map(rule => this.matchKey(rule)));
      this.matched = new Set([...this.matched].filter(key => present.has(key)));
    },

    matchKey(rule) {
      return rule.device + '|' + rule.id;
    },

    isMatch(rule) {
      return this.matched.has(this.matchKey(rule));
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

    toggleRule(rule) {
      rule.isProcessing = true;
      const url = rule.disabled ? '/api/acl/enable' : '/api/acl/disable';
      this.error = '';
      axios.post(url, { device: rule.device, id: rule.id })
        .catch(error => {
          console.error(error);
          this.error = (error.response && error.response.data && error.response.data.error) || error.message;
        })
        .finally(() => {
          rule.isProcessing = false;
        });
    },

    getClass(rule) {
      if (!rule.active) {
        return 'table-warning';
      } else if (!rule.mac && !rule.disabled) {
        return 'table-danger';
      } else if (rule.mac && rule.interface && rule.action){
        return'table-dark';
      } else {
        if (!rule.disabled){
          return 'table-secondary';
        }
      }
    },

    toggleMac() {
      this.showFullMac = !this.showFullMac;
    },

    toggleComment() {
      this.showFullComment = !this.showFullComment;
    }
  }
};
</script>

<style>
/* status as text besides the row tint */
.raw-acl-page tr.table-warning > td:first-child::after {
  content: ' inactive';
}
.raw-acl-page tr.table-danger > td:first-child::after {
  content: ' catch-all';
}
.raw-acl-page tr.table-secondary > td:first-child::after {
  content: ' incomplete';
}

.raw-acl-page .table-responsive {
  display: block;
  width: 100%;
  overflow-x: auto;
}

.raw-acl-page .table {
  width: 100%;
  table-layout: auto;
}

.raw-acl-page th,
.raw-acl-page td {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.raw-acl-page .mac-header,
.raw-acl-page .comment-header {
  cursor: pointer;
}

.raw-acl-page .mac-address {
  display: inline-block;
  width: 70px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  cursor: pointer;
}

.raw-acl-page .full-mac .mac-address {
  width: auto;
  white-space: normal;
}

.raw-acl-page .full-comment .comment {
  white-space: normal;
}
</style>
