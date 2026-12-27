<template>
    <section class="configuration-page">
      <div class="page-narrow">
        <h1 class="text-center">Configuration</h1>
        <dl class="row">
          <dt class="col-sm-3">Log Directory</dt>
          <dd class="col-sm-9">{{ configuration.global.log_dir }}</dd>
          <dt class="col-sm-3">Username</dt>
          <dd class="col-sm-9">{{ configuration.global.username }}</dd>
          <dt class="col-sm-3">Port</dt>
          <dd class="col-sm-9">{{ configuration.global.port }}</dd>
        </dl>
      </div>
      <h4>Network Devices</h4>
      <table class="table table-striped table-sm table-stack">
        <thead>
          <tr><th>Name</th><th>Address</th><th>Type</th><th>Port</th><th>Username</th></tr>
        </thead>
        <tbody>
          <tr v-for="device in configuration.devices" :key="device.name">
            <td data-label="Name">{{ device.name }}</td>
            <td data-label="Address">{{ device.address }}</td>
            <td data-label="Type">{{ device.type === 'capsman' ? 'Legacy CAPsMAN' : 'wifi package' }}</td>
            <td data-label="Port">{{ port(device) }}</td>
            <td data-label="Username">{{ username(device) }}</td>
          </tr>
        </tbody>
      </table>
      <div class="page-narrow">
        <router-link to="/" class="btn btn-secondary btn-sm">Back</router-link>
        <br>
      </div>
    </section>
  </template>

  <script>
  import axios from 'axios';

  export default {
    data() {
      return {
        configuration: { global: {}, devices: [] }
      };
    },
    methods: {
      port(device) {
        const global = this.configuration.global.port;
        return device.port ?? (global ? `${global} (global)` : '22 (default)');
      },
      username(device) {
        const global = this.configuration.global.username;
        return device.username ?? (global ? `${global} (global)` : 'not set: Patyk skips this device');
      }
    },
    mounted() {
      axios.get('/api/configuration')
        .then(response => {
          this.configuration = response.data;
        })
        .catch(error => {
          console.error(error);
        });
    }
  };
  </script>

  <style scoped>
  td {
    overflow-wrap: anywhere;
  }
  </style>
