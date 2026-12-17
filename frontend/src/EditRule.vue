<template>
    <section class="edit-rule-page">
      <div class="page-narrow">
        <h1 class="text-center">Edit Rule</h1>
        <div v-if="error" class="alert alert-danger">{{ error }}</div>
        <form @submit.prevent="updateRule">
          <div class="row mb-3">
            <div class="col-sm-7">
              <label for="comment">Comment</label>
              <input type="text" v-model="rule.comment" class="form-control" id="comment">
            </div>
            <div class="col-sm-7">
              <label for="mac">MAC Address</label>
              <input type="text" v-model="rule.mac" class="form-control" id="mac">
            </div>
            <div class="col-sm-7">
              <label for="interface">Interface</label>
              <input type="text" v-model="rule.interface" class="form-control" id="interface">
            </div>
            <div class="col-sm-7">
              <label for="action">Action</label>
              <select v-model="rule.action" class="form-select" id="action">
                <option value="accept">accept</option>
                <option value="reject">reject</option>
              </select>
            </div>
            <div class="d-grid gap-2 d-md-flex mt-3">
              <button type="submit" class="btn btn-primary btn-sm">Save Changes</button>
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

  export default {
    data() {
      return {
        rule: {},
        error: ''
      };
    },
    mounted() {
      const { device, ruleId } = this.$route.params;
      axios.get(`/api/acl/rule/${encodeURIComponent(device)}/${encodeURIComponent(ruleId)}`)
        .then(response => {
          this.rule = response.data;
        })
        .catch(error => {
          console.error(error);
        });
    },
    methods: {
      updateRule() {
        const { device, id, comment, mac, interface: iface, action } = this.rule;
        this.error = '';
        axios.post('/api/acl/rule/update', { device, id, comment, mac, interface: iface, action })
          .then(response => {
            if (response.data.success) {
              this.$router.push('/acl');
            }
          })
          .catch(error => {
            console.error(error);
            this.error = (error.response && error.response.data && error.response.data.error) || error.message;
          });
      }
    }
  };
  </script>
